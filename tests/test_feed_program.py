"""Phase 7.33a: one Python program per feed (docs/plans/phase-7.33a.md). No model call: generate_code() fills a template
with the engine's own statements, and the program run on a file gives what the engine gives for the same configuration.

T1  pipeline/<feed_code>.py: DuckDB, a function per mapped column and per rule, rules in parallel, each function's error a
    row of exception_log. (a) equivalence with the engine on the demo feeds, (b) a failing rule is logged and the others
    run, (c) it parses and imports only duckdb and the standard library.
T2  pipeline/<feed_code>_spark.py: the same over a SparkSession; run only where pyspark is installed.
T3  the code hash changes but a feed live before this change still loads (the engine compares ids, not the hash).
"""

from __future__ import annotations

import ast
import importlib.util
import sys
import uuid
from pathlib import Path

import pytest

from core.domain.load import Load
from core.domain.rules import RuleReference
from core.engine.codegen import generate_code, sha256_of
from core.engine.passthrough import json_value
from core.engine.references import ReferenceTable
from core.engine.run import Configuration, LoadPlan, MappedColumn, RuleToRun, execute_load
from core.engine.sandbox import reference_sql
from ports.storage.local import LocalBlobStore
from tests.test_commit_visibility import own_schema  # noqa: F401 (own_schema is a fixture)

STDLIB = set(sys.stdlib_module_names) | {"__future__"}


def load_program(text: str, folder: Path, name: str = "feed_program"):
    path = folder / f"{name}.py"
    path.write_text(text, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"{name}_{uuid.uuid4().hex}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def imported(text: str) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    return names


def engine_run(config: Configuration, csv: bytes, blobs: LocalBlobStore, *, purpose: str | None = None,
               rule_timeout_seconds: float = 10, references: dict | None = None):
    key = f"program-test/{uuid.uuid4().hex}.csv"
    blobs.put(key, csv)
    plan = LoadPlan(load=Load.model_construct(file_ref=key, purpose=purpose), configuration_changed=False,
                    columns=config.columns, rules=config.rules, transformations=config.transformations,
                    key_policy=config.key_policy, references=references or {})
    return execute_load(plan, blob_store=blobs, rule_timeout_seconds=rule_timeout_seconds)


def program_records(summary: dict) -> list[tuple]:
    return [(r["row"], {k: json_value(v) for k, v in r["values"].items()}, r["flags"]) for r in summary["records"]]


def engine_records(outcome) -> list[tuple]:
    return [(r.row_number, r.values, r.flags) for r in outcome.records]


# ---------------------------------------------------------------- a small configuration (no database)

SMALL = Configuration(
    columns=[MappedColumn(source_field="TICKER", element_key="ticker", data_type="string", mapping_id=uuid.uuid4()),
             MappedColumn(source_field="Close Price", element_key="close_price", data_type="decimal",
                          mapping_id=uuid.uuid4())],
    rules=[RuleToRun(rule_id=uuid.uuid4(), rule_key="close_present", sql='SELECT _row FROM curated WHERE "close_price" IS NULL'),
           RuleToRun(rule_id=uuid.uuid4(), rule_key="ticker_is_number",  # fails at run time: 'ABC' is not an integer
                     sql='SELECT _row FROM curated WHERE CAST("ticker" AS INTEGER) > 0'),
           RuleToRun(rule_id=uuid.uuid4(), rule_key="close_over_100", sql='SELECT _row FROM curated WHERE "close_price" > 100')],
    transformations=[], key_policy=None)
SMALL_CSV = "TICKER,Close Price,NOTE\nABC,101.5,x\nDEF,,y\nGHI,99,z\n"


def small_code():
    return generate_code(feed_code="syn_small", feed_name="Small", configuration=SMALL, header=["TICKER", "Close Price", "NOTE"])


def test_c_the_program_parses_and_imports_only_duckdb_and_the_standard_library():
    code = small_code()
    text = code.files["pipeline/syn_small.py"]
    ast.parse(text)
    assert imported(text) <= STDLIB | {"duckdb"}, imported(text) - STDLIB
    for name in ("def setup(", "def curate(", "def cast_ticker(", "def cast_close_price(", "def rule_close_present(",
                 "def rule_ticker_is_number(", "def main(", "ThreadPoolExecutor", "exception_log"):
        assert name in text, name
    for statement in code.always_run:  # code shown = code run: every statement the engine always runs is in the program
        assert repr(statement) in text, statement
    assert repr(SMALL.rules[0].sql) in text


def test_c_a_file_with_other_columns_gets_the_staging_table_the_engine_builds(tmp_path):
    from core.engine.sandbox import staging_ddl_sql

    program = load_program(small_code().files["pipeline/syn_small.py"], tmp_path)
    assert program.staging_ddl(program.PROFILE_HEADER) == program.STAGING_DDL
    other = ["NOTE", 'Close "Price"', "TICKER"]
    assert program.staging_ddl(other) == staging_ddl_sql(other)


def test_b_a_rule_that_fails_is_logged_once_and_the_others_still_run(tmp_path):
    program = load_program(small_code().files["pipeline/syn_small.py"], tmp_path)
    file = tmp_path / "small.csv"
    file.write_text(SMALL_CSV, encoding="utf-8")

    summary = program.main(str(file))

    assert summary["held"] == "rule_error" and summary["rows"] == 3  # 7.33b: held, as the engine holds a scheduled load
    log = summary["exception_log"]
    assert [(e["function"], e["rule_key"], e["column_name"]) for e in log] == [
        ("rule_ticker_is_number", "ticker_is_number", None)]
    assert "ABC" in log[0]["error"] and log[0]["at"] is not None
    assert summary["flags"] == {"close_present": 1, "close_over_100": 1}
    assert [(r["row"], r["flags"]) for r in summary["records"]] == [(1, ["close_over_100"]), (2, ["close_present"]), (3, [])]


def test_7_33b_a_failing_rule_gives_the_engines_held_reason_rule_keys_and_flags(tmp_path):
    program = load_program(small_code().files["pipeline/syn_small.py"], tmp_path)
    file = tmp_path / "small.csv"
    file.write_text(SMALL_CSV, encoding="utf-8")
    summary = program.main(str(file))
    outcome = engine_run(SMALL, file.read_bytes(), LocalBlobStore(tmp_path / "blob"), purpose="scheduled")

    assert outcome.failed is None  # a scheduled load carries on; step 15 holds it for its rule_errors
    validated = outcome.stages[2]
    assert summary["held"] == "rule_error"
    assert [e["rule_key"] for e in summary["exception_log"]] == [e["rule_key"] for e in validated.detail["rule_errors"]]
    assert summary["flags"] == validated.detail["rules"]
    assert program_records(summary) == engine_records(outcome)


SLOW_RULE = RuleToRun(rule_id=uuid.uuid4(), rule_key="slow",
                      sql='SELECT _row FROM curated WHERE (SELECT sum(range) FROM range(50000000000)) < 0')


def test_7_33b_a_slow_rule_times_out_in_the_program_and_the_others_run(tmp_path):
    config = SMALL.model_copy(update={"rules": [SLOW_RULE, SMALL.rules[2]]})
    code = generate_code(feed_code="syn_slow", feed_name="Slow", configuration=config, header=["TICKER", "Close Price", "NOTE"])
    assert "RULE_TIMEOUT_SECONDS = 5" in code.files["pipeline/syn_slow.py"]
    program = load_program(code.files["pipeline/syn_slow.py"], tmp_path)
    file = tmp_path / "small.csv"
    file.write_text(SMALL_CSV, encoding="utf-8")

    summary = program.main(str(file), rule_timeout_seconds=1)

    assert summary["held"] == "rule_error"
    (logged,) = summary["exception_log"]
    assert (logged["function"], logged["rule_key"]) == ("rule_slow", "slow") and "stopped after 1" in logged["error"]
    assert summary["flags"] == {"close_over_100": 1}
    outcome = engine_run(config, file.read_bytes(), LocalBlobStore(tmp_path / "blob"), purpose="scheduled",
                         rule_timeout_seconds=1)
    assert [e["rule_key"] for e in outcome.stages[2].detail["rule_errors"]] == ["slow"]
    assert program_records(summary) == engine_records(outcome)


def test_b_an_unreadable_value_holds_the_file_like_the_engine(tmp_path):
    program = load_program(small_code().files["pipeline/syn_small.py"], tmp_path)
    file = tmp_path / "bad.csv"
    file.write_text("TICKER,Close Price,NOTE\nABC,not a number,x\n", encoding="utf-8")
    summary = program.main(str(file))
    assert summary["held"] == "values_do_not_cast" and summary["records"] == []
    assert [(e["function"], e["column_name"], e["rows_affected"]) for e in summary["exception_log"]] == [
        ("cast_close_price", "Close Price", 1)]
    outcome = engine_run(SMALL, file.read_bytes(), LocalBlobStore(tmp_path / "blob"))
    assert outcome.failed.reason == "values_do_not_cast"


# ---------------------------------------------------------------- 7.32b a rule that reads another feed's released data

MASTER = RuleReference(feed_code="syn_master", element_key="ticker")
KNOWN_TICKER = RuleToRun(rule_id=uuid.uuid4(), rule_key="ticker_known", references=[MASTER],
                         sql=f'SELECT _row FROM curated WHERE "ticker" IS NOT NULL AND "ticker" NOT IN '
                             f'(SELECT value FROM "{MASTER.table}")')
REFERRING = SMALL.model_copy(update={"rules": [SMALL.rules[0], KNOWN_TICKER, SMALL.rules[2]]})
KNOWN = ["ABC", "GHI", "XYZ"]  # DEF is not in the master: row 2 is flagged


def referring_code():
    return generate_code(feed_code="syn_ref", feed_name="Referring", configuration=REFERRING,
                         header=["TICKER", "Close Price", "NOTE"])


def test_7_32b_the_program_declares_each_rules_references_and_takes_them_in_main(tmp_path):
    code = referring_code()
    text = code.files["pipeline/syn_ref.py"]
    ast.parse(text)
    assert imported(text) <= STDLIB | {"duckdb"}
    assert f"RULE_REFERENCES = {{'ticker_known': [{MASTER.table!r}]}}" in text
    assert "def main(path, refs=None, rule_timeout_seconds=RULE_TIMEOUT_SECONDS):" in text
    assert repr(reference_sql(MASTER.table, "string")) in text  # code shown = code run: the engine's own statement
    assert reference_sql(MASTER.table, "string") in code.statements
    assert f"reads {MASTER.table}" in code.files["README.md"]
    plain = small_code().files["pipeline/syn_small.py"]  # a feed with no reference rule: no reference text at all
    assert "refs" not in plain and "REFERENCE" not in plain and "def main(path, rule_timeout_seconds" in plain


def test_7_32b_with_the_reference_the_program_and_the_engine_give_the_same_flags(tmp_path):
    program = load_program(referring_code().files["pipeline/syn_ref.py"], tmp_path)
    file = tmp_path / "small.csv"
    file.write_text(SMALL_CSV, encoding="utf-8")
    summary = program.main(str(file), refs={MASTER.table: KNOWN})
    read = {MASTER.table: ReferenceTable(table=MASTER.table, feed_code="syn_master", element_key="ticker",
                                         data_type="string", values=KNOWN)}
    outcome = engine_run(REFERRING, file.read_bytes(), LocalBlobStore(tmp_path / "blob"), purpose="scheduled",
                         references=read)
    assert outcome.failed is None and "rule_errors" not in outcome.stages[2].detail
    assert summary["held"] is None and summary["exception_log"] == []
    assert summary["flags"] == outcome.stages[2].detail["rules"] == {"close_present": 1, "ticker_known": 1,
                                                                    "close_over_100": 1}
    assert program_records(summary) == engine_records(outcome)
    from tests.test_codegen import BOOKKEEPING  # code shown = code run, as test_codegen.py checks it

    assert {s for s in outcome.executed_sql if s not in BOOKKEEPING} <= set(referring_code().statements)


def test_7_32b_a_missing_reference_gives_the_same_held_reason_and_log_in_the_program_and_the_engine(tmp_path):
    program = load_program(referring_code().files["pipeline/syn_ref.py"], tmp_path)
    file = tmp_path / "small.csv"
    file.write_text(SMALL_CSV, encoding="utf-8")
    summary = program.main(str(file))  # no refs: syn_master has released nothing
    outcome = engine_run(REFERRING, file.read_bytes(), LocalBlobStore(tmp_path / "blob"), purpose="scheduled")
    (logged,) = summary["exception_log"]
    (error,) = outcome.stages[2].detail["rule_errors"]
    assert summary["held"] == "rule_error"
    assert (logged["function"], logged["rule_key"], logged["error"]) == (
        "rule_ticker_known", "ticker_known", "reference not released: syn_master")
    assert (error["rule_key"], error["error"]) == ("ticker_known", "reference not released: syn_master")
    assert summary["flags"] == outcome.stages[2].detail["rules"] == {"close_present": 1, "close_over_100": 1}
    assert program_records(summary) == engine_records(outcome)


def test_7_32b_the_spark_text_declares_and_loads_the_references_too():
    text = referring_code().files["pipeline/syn_ref_spark.py"]
    ast.parse(text)
    assert imported(text) <= STDLIB | {"pyspark"}
    for name in ("RULE_REFERENCES = ", "def load_references(spark, refs):", "def missing_reference(rule_key, refs):",
                 "def main(path, refs=None, spark=None, rule_timeout_seconds=RULE_TIMEOUT_SECONDS):",
                 f"`{MASTER.table}`"):
        assert name in text, name


def test_t3_the_readme_names_the_program_and_its_functions():
    readme = small_code().files["README.md"]
    assert "## Program" in readme
    for name in ("pipeline/syn_small.py", "pipeline/syn_small_spark.py", "cast_ticker", "rule_close_present", "exception_log"):
        assert name in readme, name


# ---------------------------------------------------------------- (a) the demo feeds, onboarded on the mock

DEMO = {
    "syn_eod_prices": ["SYN_EOD_Prices_v1_2026-11-30.xlsx", "SYN_EOD_Prices_v2_2026-12-01.xlsx",
                       "SYN_EOD_Prices_v2_breaking_2026-12-01.xlsx"],
    "syn_bond_reference": ["SYN_Bond_Reference_v1.xlsx", "SYN_Bond_Reference_v2.xlsx", "SYN_Bond_Reference_v2_breaking.xlsx"],
}


async def onboarded(own_schema, tmp_path, code: str):  # noqa: F811
    """The demo feed onboarded through the API on the mock up to the Go-live step (plan, assumption 5): its configuration
    and its generated code. The bonds get the hand-written lot-size rule, as in test_demo_data_scores.py."""
    from core.engine.run import configuration_of
    from core.steps.codegen import code_for_feed
    from tests.schedules import ONE_TIME, SCHEDULE
    from tests.test_api_onboarding import OCTET, OP, Real, advance_to
    from tests.test_demo_data_scores import LOT_RULE, generate

    # 7.42: price_source_present is no longer offered (PRICE_SOURCE is not complete in the file), so the prices get the same
    # rule by hand: it flags a row in both loaded variants, which the flag comparison below needs
    HAND_RULE = {"syn_bond_reference": LOT_RULE,
                 "syn_eod_prices": {"kind": "rule", "rule_key": "price_source_present", "description": "A price has a source",
                                    "sql": 'SELECT _row FROM curated WHERE "price_source" IS NULL', "element_keys": ["price_source"]}}
    folder = generate(tmp_path / "demo")
    first = DEMO[code][0]
    real = Real(own_schema, tmp_path)
    async with real.app() as r:
        stored = await r.client.post("/api/amaze/uploads", params={"filename": first}, headers={**OP, **OCTET},
                                     content=(folder / first).read_bytes())
        assert stored.status_code == 200, stored.text
        confirmed = await r.client.post(f"/api/amaze/uploads/{stored.json()['upload_id']}/confirm", headers=OP, json={
            "filename": first, "feed_code": code, "feed_name": code, "sheet": None, "header_row": None,
            "schedule": SCHEDULE if code == "syn_eod_prices" else ONE_TIME})
        assert confirmed.status_code == 200, confirmed.text
        oid, feed = confirmed.json()["onboarding_id"], confirmed.json()["feed_id"]
        if code in HAND_RULE:
            await advance_to(r, oid, "rules")
            await r.call("POST", f"/{oid}/items", json=HAND_RULE[code])
        await advance_to(r, oid, "go_live")
        with real.sf() as session:
            return folder, configuration_of(session, uuid.UUID(feed)), code_for_feed(session, uuid.UUID(feed))


@pytest.mark.anyio
@pytest.mark.parametrize("code", sorted(DEMO))
async def test_a_the_program_gives_the_engines_records_and_flags_on_every_demo_variant(own_schema, tmp_path, code):  # noqa: F811
    from core.steps.s00_intake import to_canonical

    folder, config, generated = await onboarded(own_schema, tmp_path, code)
    assert config.rules and config.columns
    program = load_program(generated.files[f"pipeline/{code}.py"], tmp_path)
    blobs = LocalBlobStore(tmp_path / "engine-blob")
    seen = []
    for name in DEMO[code]:
        csv, _ = to_canonical((folder / name).read_bytes(), name, None)
        file = tmp_path / f"{name}.csv"
        file.write_bytes(csv)
        outcome = engine_run(config, csv, blobs)
        summary = program.main(str(file))
        if outcome.failed is None:
            assert summary["held"] is None and summary["exception_log"] == [], (name, summary["exception_log"])
            assert program_records(summary) == engine_records(outcome), name
            assert summary["flags"] == outcome.stages[2].detail["rules"], name
            assert summary["rows"] == outcome.stages[-1].rows_in, name
        else:
            assert summary["held"] == outcome.failed.reason and summary["records"] == [], name
            assert summary["exception_log"], name
        seen.append((name, outcome.failed.reason if outcome.failed else "loaded",
                     sum(1 for r in outcome.records if r.flags),
                     csv.decode("utf-8").splitlines()[0].split(",") != program.PROFILE_HEADER))
    print(code, seen)
    assert [s[1] for s in seen] == ["loaded", "loaded", "mapped_column_missing"]
    assert all(s[2] > 0 for s in seen[:2])  # each loaded variant has flagged rows, so the flags are really compared
    assert [s[3] for s in seen] == [False, True, True]  # v2's columns differ from the profile's: the file's own staging table


# ---------------------------------------------------------------- T2 PySpark


def test_t2_the_spark_program_parses_and_runs_where_pyspark_is_installed(tmp_path):
    text = small_code().files["pipeline/syn_small_spark.py"]
    ast.parse(text)
    assert imported(text) <= STDLIB | {"pyspark"}, imported(text) - STDLIB
    for name in ("def setup(", "def curate(", "def cast_ticker(", "def rule_close_present(", "def main(", "SparkSession",
                 "exception_log", "ThreadPoolExecutor"):
        assert name in text, name
    pytest.importorskip("pyspark", reason="pyspark not installed")
    program = load_program(text, tmp_path, "spark_program")
    file = tmp_path / "small.csv"
    file.write_text(SMALL_CSV, encoding="utf-8")
    summary = program.main(str(file))
    outcome = engine_run(SMALL.model_copy(update={"rules": [SMALL.rules[0], SMALL.rules[2]]}), file.read_bytes(),
                         LocalBlobStore(tmp_path / "blob"))
    assert [(r["row"], r["flags"]) for r in summary["records"] if r["flags"]] == [
        (r.row_number, r.flags) for r in outcome.records if r.flags]


# ---------------------------------------------------------------- T3 a feed live before this change still loads


def test_t3_a_feed_live_before_the_program_existed_still_loads(db_session, glossary, tmp_path, monkeypatch):
    import core.steps.codegen as step_codegen
    from core.engine.run import plan_load, record_load
    from core.repositories.code_versions import CodeVersionRepository
    from core.repositories.loads import LoadRepository
    from tests.configured import loadable_feed, volume_csv

    new_generate = step_codegen.generate_code

    def before_7_33a(**kw):  # the generator as it was: no pipeline/ files
        code = new_generate(**kw)
        files = {p: t for p, t in code.files.items() if not p.startswith("pipeline/")}
        return code.model_copy(update={"files": files, "sha256": sha256_of(files)})

    monkeypatch.setattr(step_codegen, "generate_code", before_7_33a)
    feed_id, live = loadable_feed(db_session, code="syn_live_before")
    monkeypatch.setattr(step_codegen, "generate_code", new_generate)
    pinned = CodeVersionRepository(db_session).latest(feed_id)
    assert pinned.id == live.code_version_id
    now = step_codegen.code_for_feed(db_session, feed_id)
    assert not any(p.startswith("pipeline/") for p in pinned.files) and pinned.sha256 != now.sha256  # the hash changed

    blobs = LocalBlobStore(tmp_path / "blob")
    csv = volume_csv(rows=4, flagged=1).encode()
    loads = LoadRepository(db_session)
    blobs.put(f"raw/{feed_id}/d.csv", csv)
    load = loads.create(feed_id=feed_id, file_ref=f"raw/{feed_id}/d.csv", purpose="scheduled", go_live_id=live.id)
    loads.record_arrival(load.id, outcome="on_time_complete", detail={}, content_sha256="cd" * 32)
    plan = plan_load(db_session, load.id)
    assert plan.configuration_changed is False
    outcome = execute_load(plan, blob_store=blobs, rule_timeout_seconds=10)
    assert outcome.failed is None and [r.flags for r in outcome.records][0] == ["volume_over_100000"]
    assert record_load(db_session, plan, outcome).load.status == "loaded"
