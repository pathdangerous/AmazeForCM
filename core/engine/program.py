"""The load program of a feed (phase 7.33a; plan docs/plans/phase-7.33a.md): one Python file per feed, from templates filled
with the engine's own statements. No model (rule 2), and the engine never runs these files: they are code to show and deploy.

    duckdb_program()   pipeline/<feed_code>.py        DuckDB in memory; imports only duckdb and the standard library
    spark_program()    pipeline/<feed_code>_spark.py  the same functions over a SparkSession (text for deployment only)

Both carry the statements codegen.py writes to the SQL files (staging DDL, load, the cast, each column's unreadable-value
check, the duplicate-key policy, the curated rows, each rule's SQL), so code shown = code run. Functions: setup, curate,
cast_<column> per mapped column, duplicate_keys, rule_<rule_key> per rule, main. The column checks and the rules run in
parallel, each on its own cursor; a function's own error is one row of `exception_log` and the others carry on. A held file
(a missing column, a value that does not cast, repeated keys under `hold`) runs no rule, as in the engine; a failing rule
does not hold the program (the engine still fails the load on one until phase 7.33b).
"""

from __future__ import annotations

import re

from core.engine.curate import (
    Found,
    curated_rows_sql,
    curated_sql,
    duplicate_probe_sql,
    keep_last_sql,
    key_columns_found,
    uncast_sql,
)
from core.engine.sandbox import HEADER_SQL, raw_load_sql, reference_sql, staging_ddl_sql
from core.engine.transform import STRPTIME, TYPE_SQL, column_sql, literal

LOG_COLUMNS = ("function", "rule_key", "column_name", "error", "rows_affected", "at")
# 7.33b: the setting's default (ports.config RULE_TIMEOUT_SECONDS); fixed text, so the code does not depend on a deployment
RULE_TIMEOUT_SECONDS = 5
# Spark's datetime patterns for the parse_date formats (transform.STRPTIME holds DuckDB's)
SPARK_DATE = {"%d-%m-%Y": "dd-MM-yyyy", "%m-%d-%Y": "MM-dd-yyyy", "%d/%m/%Y": "dd/MM/yyyy", "%m/%d/%Y": "MM/dd/yyyy",
              "%Y-%m-%d": "yyyy-MM-dd", "%Y%m%d": "yyyyMMdd", "%d.%m.%Y": "dd.MM.yyyy"}
assert set(SPARK_DATE) == set(STRPTIME.values())
# 7.32b: Spark's name of each element type (transform.TYPE_SQL holds DuckDB's), for a reference table's cast
SPARK_TYPE = {"string": "STRING", "integer": "BIGINT", "decimal": "DECIMAL(38,10)", "date": "DATE", "datetime": "TIMESTAMP",
              "boolean": "BOOLEAN"}
assert set(SPARK_TYPE) == set(TYPE_SQL)


def function_names(prefix: str, items: list[str]) -> list[str]:
    """`<prefix>_<item>`: lower case, every character outside [a-z0-9_] as `_`, a repeated name suffixed _2, _3."""
    used: set[str] = set()
    names = []
    for item in items:
        base = f"{prefix}_{re.sub(r'[^a-z0-9_]', '_', item.lower())}"
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{base}_{n}"
        used.add(name)
        names.append(name)
    return names


def program_functions(found: list[Found], configuration) -> tuple[list[str], list[str]]:
    """(the cast_ names, the rule_ names), in column and rule order (the README names them)."""
    return (function_names("cast", [f.source_field for f in found]),
            function_names("rule", [r.rule_key for r in configuration.rules]))


def _doc(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')


class _Parts:
    """The statements of one configuration, in DuckDB SQL, as the engine runs them."""

    def __init__(self, header: list[str], found: list[Found], configuration):
        self.header = header
        self.found = found
        self.configuration = configuration
        self.casts, self.rule_names = program_functions(found, configuration)
        policy = configuration.key_policy
        keys, _ = key_columns_found(found, policy.key_columns) if policy else ([], [])
        self.policy = policy.policy if policy and keys else None
        self.keys = [k.element_key for k in keys]
        self.probe = duplicate_probe_sql(keys) if self.policy else None
        self.keep_last = keep_last_sql(keys) if self.policy == "keep_last" else None
        self.curated = curated_sql(found) if found else None
        self.rows = curated_rows_sql(found) if found else None
        # 7.32b: table -> (feed code, element, element type), from the rules that declare references (none: no text added).
        # A reference names an element the feed maps (rule_references.py), so its glossary type is the mapped column's.
        types = {c.element_key: c.data_type for c in configuration.columns}
        self.references = {ref.table: (ref.feed_code, ref.element_key, types.get(ref.element_key, "string"))
                           for rule in configuration.rules for ref in rule.references}
        self.rule_references = {rule.rule_key: [ref.table for ref in rule.references]
                                for rule in configuration.rules if rule.references}


def _head(feed_code: str, feed_name: str, engine: str, run: str) -> list[str]:
    return [
        f'"""{_doc(feed_name)} ({_doc(feed_code)}): the load program, generated by Amaze from the approved configuration.',
        "",
        "Do not edit this file: change the configuration and a new code version is generated. The statements are the ones",
        f"the Amaze engine runs for this configuration. {engine}",
        "",
        f"Run: {run}",
        "",
        "Functions: setup (the staging table and the file), curate (the cast of every mapped column), cast_<column> (one per",
        "mapped column: its values that did not cast), duplicate_keys (the key policy), rule_<key> (one per approved rule)",
        "and main(path). The column checks and the rules run in parallel. A function's own error is written as one row of",
        "exception_log and the others carry on. A missing column, a value that does not cast or repeated keys under `hold`",
        "hold the file: no rule runs and no record is returned, as in the engine. A rule that errors or runs past",
        "RULE_TIMEOUT_SECONDS holds the file too (reason rule_error), with the records and the flags of the other rules.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
    ]


def _constants(p: _Parts, feed_code: str, quote) -> list[str]:
    found = p.found
    return [
        f"FEED_CODE = {feed_code!r}",
        f"PROFILE_HEADER = {p.header!r}  # the file's columns as the last profile saw them",
        f"MAPPED_COLUMNS = {[f.source_field for f in found]!r}  # matched to the file's columns in any case",
        f"ELEMENT_KEYS = {[f.element_key for f in found]!r}  # the curated columns, in this order",
        f"CURATED_SQL = {quote(p.curated)!r}",
        f"CURATED_ROWS_SQL = {quote(p.rows)!r}",
        f"KEY_POLICY = {p.policy!r}  # on {p.keys!r}",
        f"DUPLICATE_PROBE_SQL = {quote(p.probe)!r}",
        'DUPLICATE_RULE_KEY = "duplicate_key"',
        f"RULE_TIMEOUT_SECONDS = {RULE_TIMEOUT_SECONDS}  # each rule function is stopped after this (main() can change it)",
        f"LOG_COLUMNS = {LOG_COLUMNS!r}",
        "",
        "",
        "class Failed(Exception):",
        '    """An expected failure of a function, with the number of rows it affects."""',
        "",
        "    def __init__(self, message, rows=None):",
        "        super().__init__(message)",
        "        self.rows = rows",
        "",
        "",
        "def _text(exc):",
        "    return str(exc).splitlines()[0] if str(exc) else type(exc).__name__",
        "",
        "",
        "def columns_present(header):",
        '    """The mapped columns the file lacks."""',
        "    have = {name.lower() for name in header}",
        "    return [column for column in MAPPED_COLUMNS if column.lower() not in have]",
        "",
    ]


def _column_and_rule_functions(p: _Parts, quote, cursor: str) -> list[str]:
    lines: list[str] = []
    for name, f in zip(p.casts, p.found, strict=True):
        cast = f"TRY_CAST({column_sql(f.header, f.steps)} AS {TYPE_SQL[f.data_type]})"
        lines += ["", f"def {name}({cursor}):",
                  f'    """{_doc(f.source_field)} -> {_doc(f.element_key)} ({f.data_type}), cast in curate() as',
                  f"    {_doc(cast)}.",
                  '    Fails with the values that are not empty and did not cast."""',
                  f"    _unreadable({cursor}, {quote(uncast_sql(f))!r}, {f.source_field!r}, {f.data_type!r})", ""]
    for name, rule in zip(p.rule_names, p.configuration.rules, strict=True):
        reads = f" It reads {', '.join(ref.table for ref in rule.references)}." if rule.references else ""
        lines += ["", f"def {name}({cursor}):",
                  f'    """Rule {_doc(rule.rule_key)}: the `_row` of every row that breaks it (the approved SQL).{reads}"""',
                  f"    return _flagged({cursor}, {quote(rule.sql)!r})", ""]
    lines += ["", f"COLUMN_CHECKS = [{', '.join(f'({n!r}, {f.source_field!r}, {n})' for n, f in zip(p.casts, p.found, strict=True))}]",
              f"RULES = [{', '.join(f'({n!r}, {r.rule_key!r}, {n})' for n, r in zip(p.rule_names, p.configuration.rules, strict=True))}]",
              ""]
    return lines


_MAIN_FLOW = '''

def _held(reason, rows=0):
    return {"rows": rows, "held": reason, "flags": {}, "records": []}


def _load(con, path, timeout):
    try:
        header = setup(con, path)
    except Exception as exc:
        _log(con, "setup", error=_text(exc))
        return _held("not_a_table")
    rows = _count(con)
    if rows == 0:
        _log(con, "setup", error="The file has a header and no data rows.")
        return _held("no_data_rows")
    if not MAPPED_COLUMNS:
        _log(con, "curate", error="The feed has no current mapping, so nothing can be loaded.")
        return _held("no_mapped_columns", rows)
    missing = columns_present(header)
    for column in missing:
        _log(con, "columns_present", column_name=column, error=f"Mapped column {column} is not in the file.")
    if missing:
        return _held("mapped_column_missing", rows)
    try:
        curate(con)
    except Exception as exc:
        _log(con, "curate", error=_text(exc))
        return _held("transformation_failed", rows)
    held = None
    for (function, column, _), (_, error) in zip(COLUMN_CHECKS, _parallel(con, COLUMN_CHECKS)):
        if error:
            _log(con, function, column_name=column, error=error[0], rows=error[1])
            held = held if held == "transformation_failed" else ("values_do_not_cast" if error[2] else "transformation_failed")
    if held:
        return _held(held, rows)
    duplicates = []
    if DUPLICATE_PROBE_SQL:
        try:
            dropped, duplicates = duplicate_keys(con)
        except Exception as exc:
            _log(con, "duplicate_keys", error=_text(exc), rows=getattr(exc, "rows", None))
            return _held("duplicate_keys", rows)
        rows -= dropped
    _before_rules(con)
    flags, counts, broken = {}, {}, False
    for (function, rule_key, _), (flagged, error) in zip(RULES, _parallel(con, RULES, timeout)):
        if error:  # logged; the others still run, and the file is held for a person (as the engine holds the load)
            _log(con, function, rule_key=rule_key, error=error[0], rows=error[1])
            broken = True
            continue
        counts[rule_key] = len(flagged)
        for row in flagged:
            flags.setdefault(row, []).append(rule_key)
    if duplicates:
        counts[DUPLICATE_RULE_KEY] = len(duplicates)
        for row in duplicates:
            flags.setdefault(row, []).append(DUPLICATE_RULE_KEY)
    records = [{"row": int(row[0]), "values": dict(zip(ELEMENT_KEYS, row[1:])),
                "flags": sorted(set(flags.get(int(row[0]), [])))} for row in _curated_rows(con)]
    return {"rows": rows, "held": "rule_error" if broken else None, "flags": counts, "records": records}


def _parallel(con, functions, timeout=None):
    """Each function on a cursor of its own, at the same time: [(result, None) or (None, (error, rows, expected))]. With
    `timeout`, a function still running after that many seconds is stopped."""
    if not functions:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(functions))) as pool:
        return list(pool.map(lambda entry: _guarded(con, entry[2], timeout), functions))
'''


# 7.32b: a feed with a rule that declares references. Its program loads each reference table from `refs` (the values the
# referenced feed's latest released load holds; the caller reads them) just before the rules, as the engine loads them
# before the sandbox is locked; a rule whose table is missing from `refs` does not run and is logged with the engine's words.
_REFERENCE_FUNCTIONS = '''

def missing_reference(rule_key, refs):
    """The error of a rule whose reference table is not in `refs` (its first, in the rule's order), else None."""
    for table in RULE_REFERENCES.get(rule_key, []):
        if table not in (refs or {}):
            return "reference not released: " + REFERENCES[table][0]
    return None
'''

_REFERENCE_RULES_BEFORE = '''    _before_rules(con)
    flags, counts, broken = {}, {}, False
    for (function, rule_key, _), (flagged, error) in zip(RULES, _parallel(con, RULES, timeout)):
'''
_REFERENCE_RULES_AFTER = '''    load_references(con, refs)
    _before_rules(con)
    flags, counts, broken = {}, {}, False
    runnable = [entry for entry in RULES if missing_reference(entry[1], refs) is None]
    ran = dict(zip([entry[1] for entry in runnable], _parallel(con, runnable, timeout)))
    for function, rule_key, _ in RULES:
        missing = missing_reference(rule_key, refs)
        flagged, error = (None, (missing, None, True)) if missing else ran[rule_key]
'''


def _main_flow(p: _Parts) -> str:
    """The shared flow; with references, `_load` takes `refs` and the rules loop leaves out a rule whose table is missing."""
    if not p.references:
        return _MAIN_FLOW
    assert _REFERENCE_RULES_BEFORE in _MAIN_FLOW and "\ndef _load(con, path, timeout):\n" in _MAIN_FLOW
    return (_MAIN_FLOW.replace("\ndef _load(con, path, timeout):\n", "\ndef _load(con, path, timeout, refs=None):\n")
            .replace(_REFERENCE_RULES_BEFORE, _REFERENCE_RULES_AFTER))


def _reference_constants(p: _Parts) -> list[str]:
    if not p.references:
        return []
    return [f"REFERENCES = {p.references!r}  # table -> (feed code, element, type): its latest released load's values",
            f"RULE_REFERENCES = {p.rule_references!r}  # the reference tables each rule reads"]


def _duplicate_function(p: _Parts, quote, keep_last: str) -> list[str]:
    if p.policy is None:
        return ["", "def duplicate_keys(con):", '    """No key columns in the file: no duplicate check."""',
                "    return 0, []", ""]
    head = ["", "def duplicate_keys(con):",
            f'    """Duplicate-key policy {p.policy!r} on {_doc(", ".join(p.keys))}: (rows dropped, rows flagged)."""',
            "    shared = _query(con, DUPLICATE_PROBE_SQL)",
            "    if not shared:", "        return 0, []"]
    if p.policy == "hold":
        body = ["    keys = {tuple(row[1:-1]) for row in shared}",
                '    raise Failed(f"{len(keys)} key(s) appear more than once ({len(shared)} rows); the file is held",',
                "                 rows=len(shared))"]
    elif p.policy == "keep_last":
        body = ["    dropped = [int(row[0]) for row in shared if int(row[0]) != int(row[-1])]",
                *keep_last, "    return len(dropped), []"]
    else:
        body = ["    return 0, sorted(int(row[0]) for row in shared)"]
    return [*head, *body, ""]


def duckdb_program(*, feed_code: str, feed_name: str, header: list[str], found: list[Found], configuration) -> str:
    p = _Parts(header, found, configuration)
    same = lambda sql: sql  # noqa: E731 (DuckDB runs the engine's text as it is)
    lines = _head(feed_code, feed_name, "DuckDB in memory; the only imports are duckdb and the standard library.",
                  f"python {feed_code}.py <file.csv>{' [refs.json]' if p.references else ''}   (prints the summary as JSON)")
    lines += ["import json", "import sys", "import threading", "from concurrent.futures import ThreadPoolExecutor",
              "from datetime import datetime, timezone", "", "import duckdb", ""]
    lines += [f"HEADER_SQL = {HEADER_SQL!r}", f"STAGING_DDL = {staging_ddl_sql(header)!r}",
              f"LOAD_SQL = {raw_load_sql()!r}", f"KEEP_LAST_SQL = {p.keep_last!r}"]
    lines += _constants(p, feed_code, same)
    if p.references:  # 7.32b: the engine's own statement per reference table
        sql = {table: reference_sql(table, data_type) for table, (_, _, data_type) in p.references.items()}
        lines += _reference_constants(p) + [f"REFERENCE_SQL = {sql!r}", ""]
    lines += [
        "EXCEPTION_LOG_DDL = ('CREATE TABLE exception_log (function VARCHAR, rule_key VARCHAR, column_name VARCHAR, '",
        "                     'error VARCHAR, rows_affected BIGINT, \"at\" TIMESTAMP)')", "",
        "",
        "def staging_ddl(header):",
        '    """The staging table for a file whose columns are not the profile\'s: the engine builds it the same way."""',
        "    columns = \",\\n\".join('  \"' + name.replace('\"', '\"\"') + '\" VARCHAR' for name in header)",
        '    return "CREATE TABLE raw (\\n  _row BIGINT,\\n" + columns + "\\n)"',
        "",
        "",
        "def setup(con, path):",
        '    """The staging table (every column text, `_row` the data row number in file order), then the file into it."""',
        '    header = [row[0] for row in con.execute(HEADER_SQL, {"path": path}).fetchall()]',
        "    con.execute(STAGING_DDL if header == PROFILE_HEADER else staging_ddl(header))",
        '    con.execute(LOAD_SQL, {"path": path})',
        "    return header",
        "",
        "",
        "def curate(con):",
        '    """The cast: every mapped column, transformed as approved, to its element\'s type, in one statement."""',
        "    con.execute(CURATED_SQL)",
        "",
        "",
        "def _unreadable(cur, sql, column, data_type):",
        "    bad = cur.execute(sql).fetchall()",
        "    if bad:",
        '        raise Failed(f"{len(bad)} value(s) of {column} do not cast to {data_type}; first: row {bad[0][0]}, "',
        '                     f"{bad[0][1]!r}", rows=len(bad))',
        "",
        "",
        "def _flagged(cur, sql):",
        "    cursor = cur.execute(sql)",
        "    names = [column[0] for column in cursor.description]",
        '    if "_row" not in names:',
        '        raise Failed("a rule returns the _row of every row that breaks it; this has no _row column")',
        '    position = names.index("_row")',
        "    return sorted({int(row[position]) for row in cursor.fetchall() if row[position] is not None})",
        "",
        "",
        "def _query(con, sql):",
        "    return con.execute(sql).fetchall()",
        "",
    ]
    lines += _column_and_rule_functions(p, same, "cur")
    lines += _duplicate_function(p, same, ["    con.execute(KEEP_LAST_SQL)"])
    lines += [
        "",
        "def _guarded(con, function, timeout=None):",
        "    cur = con.cursor()",
        "    timer = threading.Timer(timeout, cur.interrupt) if timeout else None",
        "    if timer:",
        "        timer.start()",
        "    try:",
        "        return function(cur), None",
        "    except duckdb.InterruptException:",
        '        return None, (f"stopped after {timeout} s", None, True)',
        "    except Exception as exc:",
        '        return None, (_text(exc), getattr(exc, "rows", None), isinstance(exc, Failed))',
        "    finally:",
        "        if timer:",
        "            timer.cancel()",
        "        cur.close()",
        "",
        "",
        "def _log(con, function, *, rule_key=None, column_name=None, error, rows=None):",
        "    at = datetime.now(timezone.utc).replace(tzinfo=None)",
        '    con.execute("INSERT INTO exception_log VALUES (?, ?, ?, ?, ?, ?)", [function, rule_key, column_name, error, rows, at])',
        "",
        "",
        "def _count(con):",
        '    return con.execute("SELECT count(*) FROM raw").fetchone()[0]',
        "",
        "",
        "def _before_rules(con):",
        '    con.execute("SET enable_external_access = false")  # as the engine: no file or network from the rules',
        "",
        "",
        "def _curated_rows(con):",
        "    return con.execute(CURATED_ROWS_SQL).fetchall()",
    ]
    if p.references:
        lines += [
            "",
            "",
            "def load_references(con, refs):",
            '    """Each reference table a rule reads, from `refs` ({table: [values]}), built as the engine builds it."""',
            "    for table, values in (refs or {}).items():",
            "        if table in REFERENCE_SQL:",
            '            con.execute(REFERENCE_SQL[table], {"values": [None if v is None else str(v) for v in values]})',
        ] + _REFERENCE_FUNCTIONS.split("\n")
    lines += _main_flow(p).split("\n")
    refs = ", refs=None" if p.references else ""
    lines += [
        "",
        f"def main(path{refs}, rule_timeout_seconds=RULE_TIMEOUT_SECONDS):",
        '    """Load one file: {"rows", "held" (a reason or None), "flags" (per rule), "records", "exception_log"}.'
        + ('\n    `refs`: {reference table: [values]}, read from each referenced feed\'s latest released load."""'
           if refs else '"""'),
        '    con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False,',
        '                                             "autoload_known_extensions": False})',
        "    try:",
        "        con.execute(EXCEPTION_LOG_DDL)",
        f"        summary = _load(con, str(path), rule_timeout_seconds{', refs' if refs else ''})",
        '        logged = con.execute("SELECT * FROM exception_log ORDER BY rowid").fetchall()',
        '        summary["exception_log"] = [dict(zip(LOG_COLUMNS, row)) for row in logged]',
        "        return summary",
        "    finally:",
        "        con.close()",
        "",
        "",
        'if __name__ == "__main__":',
        ("    result = main(sys.argv[1], json.load(open(sys.argv[2], encoding='utf-8')) if len(sys.argv) > 2 else None)"
         if refs else "    result = main(sys.argv[1])"),
        "    print(json.dumps(result, default=str, indent=2))",
        '    sys.exit(1 if result["held"] else 0)',
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- PySpark


def spark_sql(sql: str | None) -> str | None:
    """DuckDB SQL as Spark SQL: identifier quotes become backticks (string literals are kept as they are) and a parse_date
    becomes Spark's try_to_timestamp with Spark's pattern. Anything else is the same text."""
    if sql is None:
        return None
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c not in "'\"":
            out.append(c)
            i += 1
            continue
        j, text = i + 1, []
        while j < n:
            if sql[j] == c and j + 1 < n and sql[j + 1] == c:
                text.append(c)
                j += 2
                continue
            if sql[j] == c:
                break
            text.append(sql[j])
            j += 1
        if c == "'":
            out.append(sql[i:j + 1])
        else:
            out.append("`" + "".join(text).replace("`", "``") + "`")
        i = j + 1
    result = "".join(out).replace("try_strptime(", "try_to_timestamp(")
    for duck, spark in SPARK_DATE.items():
        result = result.replace(literal(duck), literal(spark))
    return result.strip().rstrip(";").rstrip()  # spark.sql() takes one statement without its semicolon


def _spark_select(sql: str | None) -> str | None:
    """curated_sql() is `CREATE TABLE curated AS SELECT ...`: in Spark the SELECT becomes the temporary view `curated`."""
    return sql.removeprefix("CREATE TABLE curated AS ") if sql else None


def spark_program(*, feed_code: str, feed_name: str, header: list[str], found: list[Found], configuration) -> str:
    p = _Parts(header, found, configuration)
    p.curated = _spark_select(p.curated)
    lines = _head(feed_code, feed_name, "PySpark (Spark 3.5 or later): the same functions over a SparkSession, the "
                  "statements in Spark SQL.\nText for deployment only: nothing in Amaze runs it. Rule SQL is DuckDB SQL "
                  "with backtick identifiers; a rule\nthat needs a DuckDB-only function fails in its own function and is "
                  "logged.", f"spark-submit {feed_code}_spark.py <file.csv>{' [refs.json]' if p.references else ''}")
    lines += ["import json", "import sys", "import threading", "from concurrent.futures import ThreadPoolExecutor",
              "from datetime import datetime, timezone", "",
              "from pyspark.sql import SparkSession, Window", "from pyspark.sql import functions as F", ""]
    lines += [f"STAGING_DDL = {staging_ddl_sql(header)!r}  # the engine's staging table; Spark reads the CSV as text instead"]
    lines += _constants(p, feed_code, spark_sql)
    if p.references:
        types = {table: SPARK_TYPE[data_type] for table, (_, _, data_type) in p.references.items()}
        lines += _reference_constants(p) + [f"REFERENCE_TYPES = {types!r}", ""]
    lines += [
        "LOG_SCHEMA = ('function STRING, rule_key STRING, column_name STRING, error STRING, rows_affected BIGINT, '",
        "              '`at` TIMESTAMP')",
        "_LOGGED = []",
        "",
        "",
        "def setup(spark, path):",
        '    """The staging view `raw`: every column text, `_row` the data row number in file order."""',
        "    frame = spark.read.csv(path, header=True, inferSchema=False)",
        '    numbered = frame.withColumn("_row", F.row_number().over(Window.orderBy(F.monotonically_increasing_id())))',
        '    numbered.select("_row", *[F.col("`" + c.replace("`", "``") + "`") for c in frame.columns])'
        '.createOrReplaceTempView("raw")',
        "    return list(frame.columns)",
        "",
        "",
        "def curate(spark):",
        '    """The cast: every mapped column, transformed as approved, to its element\'s type, as the view `curated`."""',
        '    spark.sql(CURATED_SQL).localCheckpoint().createOrReplaceTempView("curated")',
        "",
        "",
        "def _unreadable(spark, sql, column, data_type):",
        "    bad = spark.sql(sql).collect()",
        "    if bad:",
        '        raise Failed(f"{len(bad)} value(s) of {column} do not cast to {data_type}; first: row {bad[0][0]}, "',
        '                     f"{bad[0][1]!r}", rows=len(bad))',
        "",
        "",
        "def _flagged(spark, sql):",
        "    frame = spark.sql(sql)",
        '    if "_row" not in frame.columns:',
        '        raise Failed("a rule returns the _row of every row that breaks it; this has no _row column")',
        '    return sorted({int(row["_row"]) for row in frame.select("_row").collect() if row["_row"] is not None})',
        "",
        "",
        "def _query(spark, sql):",
        "    return spark.sql(sql).collect()",
        "",
    ]
    lines += _column_and_rule_functions(p, spark_sql, "spark")
    lines += _duplicate_function(p, spark_sql, [
        '    kept = spark.table("curated").where(~F.col("_row").isin(dropped)).localCheckpoint()',
        '    kept.createOrReplaceTempView("curated")'])
    lines += [
        "",
        "def _guarded(spark, function, timeout=None):",
        '    """With `timeout`, the function\'s Spark jobs run in a job group of their own, cancelled after that many seconds."""',
        '    group, stopped = f"{FEED_CODE}-{function.__name__}-{threading.get_ident()}", threading.Event()',
        "    timer = None",
        "    if timeout:",
        "        spark.sparkContext.setJobGroup(group, function.__name__, interruptOnCancel=True)",
        "        timer = threading.Timer(timeout, lambda: (stopped.set(), spark.sparkContext.cancelJobGroup(group)))",
        "        timer.start()",
        "    try:",
        "        return function(spark), None",
        "    except Exception as exc:",
        "        if stopped.is_set():",
        '            return None, (f"stopped after {timeout} s", None, True)',
        '        return None, (_text(exc), getattr(exc, "rows", None), isinstance(exc, Failed))',
        "    finally:",
        "        if timer:",
        "            timer.cancel()",
        "",
        "",
        "def _log(spark, function, *, rule_key=None, column_name=None, error, rows=None):",
        "    _LOGGED.append((function, rule_key, column_name, error, rows, datetime.now(timezone.utc).replace(tzinfo=None)))",
        '    spark.createDataFrame(_LOGGED, LOG_SCHEMA).createOrReplaceTempView("exception_log")',
        "",
        "",
        "def _count(spark):",
        '    return spark.table("raw").count()',
        "",
        "",
        "def _before_rules(spark):",
        "    pass  # the engine switches DuckDB's external access off here; Spark has no such switch",
        "",
        "",
        "def _curated_rows(spark):",
        "    return [tuple(row) for row in spark.sql(CURATED_ROWS_SQL).collect()]",
    ]
    if p.references:  # 7.32b: each reference table a temporary view, cast as the engine casts it
        lines += [
            "",
            "",
            "def load_references(spark, refs):",
            '    """Each reference table a rule reads, from `refs` ({table: [values]}), as a temporary view `value`."""',
            "    for table, values in (refs or {}).items():",
            "        if table in REFERENCE_TYPES:",
            '            frame = spark.createDataFrame([(None if v is None else str(v),) for v in values], "v STRING")',
            '            frame.selectExpr(f"try_cast(v AS {REFERENCE_TYPES[table]}) AS value").where("value IS NOT NULL")'
            ".distinct().createOrReplaceTempView(table)",
        ] + _REFERENCE_FUNCTIONS.split("\n")
    lines += re.sub(r"\bcon\b", "spark", _main_flow(p)).split("\n")
    refs = ", refs=None" if p.references else ""
    lines += [
        "",
        f"def main(path{refs}, spark=None, rule_timeout_seconds=RULE_TIMEOUT_SECONDS):",
        '    """Load one file: {"rows", "held" (a reason or None), "flags" (per rule), "records", "exception_log"}."""',
        '    spark = spark or SparkSession.builder.appName(FEED_CODE).getOrCreate()',
        "    _LOGGED.clear()",
        '    spark.createDataFrame([], LOG_SCHEMA).createOrReplaceTempView("exception_log")',
        f"    summary = _load(spark, str(path), rule_timeout_seconds{', refs' if refs else ''})",
        '    summary["exception_log"] = [dict(zip(LOG_COLUMNS, row)) for row in _LOGGED]',
        "    return summary",
        "",
        "",
        'if __name__ == "__main__":',
        ("    result = main(sys.argv[1], json.load(open(sys.argv[2], encoding='utf-8')) if len(sys.argv) > 2 else None)"
         if refs else "    result = main(sys.argv[1])"),
        "    print(json.dumps(result, default=str, indent=2))",
        '    sys.exit(1 if result["held"] else 0)',
    ]
    return "\n".join(lines) + "\n"
