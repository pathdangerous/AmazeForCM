"""MockProvider rules (phase 3 plan, assumption 25).

One pure function per prompt id. It takes the agent's input (the JSON block that ends the user message)
and returns the output as plain data; MockProvider validates it against the response schema. No clock,
no randomness, no file or database access: the same input always gives the same output.

The rules prove the path, not the quality of an answer (phase 3 plan, risk 6).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import Any

PRIVATE_WORDS = ("internal", "private", "in-house", "proprietary")
SIMILARITY_THRESHOLD = 0.8


def _words(text: str | None) -> set[str]:
    return set(re.findall(r"[a-z]+(?:-[a-z]+)*", (text or "").lower()))


def _phrase(text: str) -> str:
    """Lower case, '_' and runs of spaces read as one space."""
    return " ".join(text.lower().replace("_", " ").split())


def intent(data: dict[str, Any]) -> dict[str, Any]:
    """private if the text, purpose or note holds a private word; otherwise public. Search the
    channels of that visibility, in the order given."""
    found = set().union(*(_words(data.get(key)) for key in ("requirement_text", "purpose", "note")))
    private = sorted(found & set(PRIVATE_WORDS))
    visibility = "private" if private else "public"
    channels = [c["channel"] for c in data.get("channels", []) if c["visibility"] == visibility]
    if private:
        reason = f"The request mentions '{private[0]}', so the data must come from the firm's own systems."
        provider = "The firm's own systems"
    else:
        reason = "Nothing in the request says the data must stay in the firm, so outside providers are searched."
        provider = "External data providers"
    return {"visibility": visibility, "provider": provider, "where_to_search": channels, "reason": reason}


def source_discovery(data: dict[str, Any]) -> dict[str, Any]:
    """Rank by the most requested items covered, then the fewest other declared fields, then the code.
    A source that covers nothing is left out."""
    elements = set(data.get("requested_elements", []))
    terms = {_phrase(t) for t in data.get("requested_terms", [])}
    wanted = len(elements) + len(terms)
    scored = []
    for candidate in data.get("candidates", []):
        declared = set(candidate.get("elements", []))
        others = {_phrase(f) for f in candidate.get("other_fields", [])}
        covered = len(elements & declared) + len(terms & others)
        if covered:
            extra = len(declared) + len(others) - covered
            scored.append((-covered, extra, candidate["code"], covered))
    ranked = [{"source_code": code,
               "reason": f"Covers {covered} of {wanted} requested items."}
              for _, _, code, covered in sorted(scored)]
    return {"ranked": ranked}


def _singular(phrase: str) -> str:
    words = phrase.split()
    if words and len(words[-1]) > 3:
        last = words[-1]
        if last.endswith("ies"):
            last = last[:-3] + "y"
        elif last.endswith("s") and not last.endswith("ss"):
            last = last[:-1]
        words[-1] = last
    return " ".join(words)


def discovery_assistant(data: dict[str, Any]) -> dict[str, Any]:
    """For each unmatched term: drop a plural ending and look for a glossary name or alias; if none,
    the closest name or alias at or above the similarity threshold. Ties go to the element key."""
    phrases = []
    for element in data.get("glossary", []):
        for phrase in [element["name"], *element.get("aliases", [])]:
            phrases.append((_phrase(phrase), element["key"]))
    suggestions = []
    for term in data.get("unmatched_terms", []):
        wanted = _singular(_phrase(term))
        exact = sorted(key for phrase, key in phrases if phrase in (wanted, _phrase(term)))
        if exact:
            suggestions.append({"term": term, "element_key": exact[0],
                                "reason": f"'{term}' is another way to say this element."})
            continue
        best = sorted((-SequenceMatcher(None, wanted, phrase).ratio(), key) for phrase, key in phrases)
        if best and -best[0][0] >= SIMILARITY_THRESHOLD:
            suggestions.append({"term": term, "element_key": best[0][1],
                                "reason": f"'{term}' is spelled almost like this element."})
    return {"suggestions": suggestions}


_KEY_WORDS = ("TICKER", "ISIN", "CUSIP", "SEDOL", "ID", "CODE")
# (one column, several columns): "Column A holds ..." and "Columns A, B hold ..."
_ISSUE_WORDS = {"duplicate_key": ("repeats a key", "repeat a key"),
                "placeholder_only": ("holds only empty cells or placeholders", "hold only empty cells or placeholders"),
                "placeholders": ("holds placeholders among real values", "hold placeholders among real values"),
                "date_as_text": ("holds dates as text", "hold dates as text"),
                "all_empty": ("is empty in every row", "are empty in every row"),
                "constant": ("holds the same value in every row", "hold the same value in every row")}


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _issue_sentence(issue: dict[str, Any]) -> str:
    columns = issue["columns"]
    if issue["kind"] == "no_identifier":  # 7.42c: the detail already names the codes and the rows
        return issue["detail"]
    if issue["kind"] in ("repeated_column", "length_outlier"):  # 7.42: the detail names the other column or the rows
        return f"Column {columns[0]}: {issue['detail']}"
    several = len(columns) > 1
    singular, plural = _ISSUE_WORDS.get(issue["kind"], (issue["kind"], issue["kind"]))
    return (f"{'Columns' if several else 'Column'} {', '.join(columns)} {plural if several else singular} "
            f"({_plural(issue['count'], 'row')}).")


def _key_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 7.8, task 3.2: the first column named like an identifier (not constant or empty); else the column with
    the most distinct values when it equals the row count; else none."""
    columns = data.get("columns", [])
    usable = [c for c in columns if not c.get("constant") and not c.get("all_empty")]
    named = next((c for c in usable if any(w in c["name"].upper() for w in _KEY_WORDS)), None)
    if named:
        return {"key_columns": [named["name"]], "confidence": 0.9,
                "key_reason": f"{named['name']} is named like an identifier."}
    rows = data.get("row_count") or 0
    best = max(usable, key=lambda c: c["distinct_count"], default=None)  # max keeps the first of equals
    if best and rows and best["distinct_count"] == rows:
        return {"key_columns": [best["name"]], "confidence": 0.6,
                "key_reason": f"{best['name']} has a different value in every row."}
    return {"key_columns": [], "confidence": 0.3, "key_reason": "No column looks like a row identifier."}


def profiler(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 4 plan, assumption 15, and phase 7.8, task 3.2. The key is proposed first; any issue Amaze found
    is worded in the summary and makes a 'meets' a 'meets_with_gaps'. The coverage rule: see _profiler_outcome."""
    out = _profiler_outcome(data)
    key = _key_fields(data)
    issues = data.get("issues", [])
    if issues:
        sentences = [_issue_sentence(i) for i in issues]
        out["summary"] = f"{out['summary']} Issues found: {' '.join(sentences)}"
        if out["recommended_outcome"] == "meets":
            out["recommended_outcome"] = "meets_with_gaps"
            out["gaps"] = sentences
    if key["key_columns"]:
        out["summary"] += f" Proposed key: {', '.join(key['key_columns'])}."
    return {**out, **key, "actions": _profile_actions(issues, key["key_columns"])}


def _profile_actions(issues: list[dict[str, Any]], key_columns: list[str]) -> list[dict[str, Any]]:
    """T1: deterministic actions from what code found. Placeholders and dates held as text are cleaned by a later agent
    ("agent applies"); an empty column, a repeated key or a constant column is for a person ("I'll do it")."""
    actions: list[dict[str, Any]] = []
    for issue in issues:
        columns, detail = issue["columns"], issue["detail"]
        if issue["kind"] == "placeholders":
            actions.append({"action": "placeholder_to_null", "columns": columns, "applied_by": "agent",
                            "params": {}, "reason": f"{columns[0]} holds placeholders that should be empty: {detail}"})
        elif issue["kind"] == "date_as_text":
            fmt = re.search(r"format ([A-Za-z/.\-]+)", detail)
            actions.append({"action": "parse_date", "columns": columns, "applied_by": "agent",
                            "params": {"format": fmt.group(1)} if fmt else {},
                            "reason": f"{columns[0]} holds dates as text, so it is read as a date. {detail}"})
        elif issue["kind"] in ("all_empty", "placeholder_only"):
            if issue["kind"] == "placeholder_only":  # cleaned, not left out: a person may still add "leave it out"
                actions.append({"action": "placeholder_to_null", "columns": columns, "applied_by": "agent", "params": {},
                                "reason": f"{columns[0]} holds only placeholders, so they become empty. {detail}"})
                continue
            actions.append({"action": "exclude_column", "columns": columns, "applied_by": "manual", "params": {},
                            "reason": f"{columns[0]} has no real value in any row, so it is better left out."})
        elif issue["kind"] == "constant":
            actions.append({"action": "add_rule", "columns": columns, "applied_by": "manual", "params": {},
                            "reason": f"{columns[0]} is the same in every row: a rule would notice when it changes."})
        elif issue["kind"] == "repeated_column":  # 7.42: the copy is left out, as Mapping's "leave it out"
            actions.append({"action": "exclude_column", "columns": columns[:1], "applied_by": "manual", "params": {},
                            "reason": f"{columns[0]} repeats {columns[1]} in every row, so it is better left out."})
        elif issue["kind"] == "length_outlier":
            actions.append({"action": "add_rule", "columns": columns, "applied_by": "manual", "params": {},
                            "reason": f"{columns[0]}: {detail} A rule on its length would flag them."})
    if key_columns:
        actions.append({"action": "key_policy", "columns": key_columns, "applied_by": "manual",
                        "params": {"policy": "flag"},
                        "reason": f"Decide what happens when a row repeats {', '.join(key_columns)}."})
    return actions


def _profiler_outcome(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 4 plan, assumption 15. A requested item not in the file, or with empty cells, is a gap (each
    gap once, in order). No gap: meets. Gaps: meets_with_gaps. No requested item in the file at all:
    rejected. A spec-only profile: meets_with_gaps if the source declares a requested item, else rejected."""
    items = [item for coverage in data.get("coverage", []) for item in coverage["items"]]
    rows = data.get("row_count") or 0
    if data.get("outcome") == "spec_only_low_confidence":
        if any(i["declared"] for i in items):
            gap = f"No data rows were profiled: {data.get('detail')}"
            return {"summary": "Only the source's spec could be read.", "recommended_outcome": "meets_with_gaps",
                    "gaps": [gap], "reasons": []}
        return {"summary": "Only the source's spec could be read, and it declares no requested item.",
                "recommended_outcome": "rejected", "gaps": [],
                "reasons": ["The source declares none of the requested items"]}
    if not items:  # an upload has no requirement: say what the file holds, never "0 of 0 requested items"
        return {"summary": f"{_plural(rows, 'row')}, {_plural(len(data.get('columns', [])), 'column')}.",
                "recommended_outcome": "meets", "gaps": [], "reasons": []}
    found = [i for i in items if i["in_file"]]
    if items and not found:
        return {"summary": f"{rows} rows; none of the requested items is in the file.",
                "recommended_outcome": "rejected", "gaps": [], "reasons": ["No requested item is in the file"]}
    gaps: list[str] = []
    for i in items:
        if not i["in_file"]:
            gap = f"{i['item']} is not in the file"
        elif i["null_rate"]:
            gap = f"{i['item']} is empty in {round(i['null_rate'] * rows)} of {rows} rows"
        else:
            continue
        if gap not in gaps:
            gaps.append(gap)
    summary = f"{rows} rows; {(n := len({i['item'] for i in found}))} of {len({i['item'] for i in items})} requested items {'is' if n == 1 else 'are'} in the file."
    return {"summary": summary, "recommended_outcome": "meets_with_gaps" if gaps else "meets", "gaps": gaps,
            "reasons": []}


_FAMILIES = (
    (re.compile(r"^(VARCHAR|TEXT|STRING)"), "string"),
    (re.compile(r"^U?(TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT)$|^INT[1248]?$"), "integer"),
    (re.compile(r"^(DOUBLE|FLOAT|REAL|DECIMAL|NUMERIC)"), "decimal"),
    (re.compile(r"^DATE$"), "date"),
    (re.compile(r"^(TIMESTAMP|DATETIME)"), "datetime"),
    (re.compile(r"^BOOL"), "boolean"),
)


def _family(duckdb_type: str | None) -> str:
    """The glossary data type of a DuckDB type; text when unknown."""
    t = (duckdb_type or "").strip().upper()
    return next((family for pattern, family in _FAMILIES if pattern.match(t)), "string")


# Phase 7.8, task 6.1 (plan assumption 41): the security master's columns, named in plain words. The mock cannot know
# a unit, so none is given here; step 05 fills the few the seed names (fixtures/glossary/units.json).
_PLAIN_COLUMNS: dict[str, tuple[str, str, str, str, list[str]]] = {  # column words -> key, name, type, definition, aliases
    "source": ("data_source", "Data source", "string", "The data source each row comes from, as named in the file.",
               ["source"]),
    "shortname": ("short_name", "Short name", "string", "A short name of the instrument or company, as given by the "
                  "source.", ["shortname"]),
    "sector": ("sector", "Sector", "string", "The industry sector of the company, as given by the source.", []),
    "region": ("region", "Region", "string", "The geographic region of the company, as given by the source.", []),
    "f_period": ("fiscal_period", "Fiscal period", "string", "The fiscal period the estimates refer to, as given by "
                 "the source.", ["f_period"]),
    "record_date": ("record_date", "Record date", "date", "The date of the record, as given by the source.", []),
    # Phase 7.42: the next day's file of Bhupen's security master; not figi, which ID_BB_GLOBAL already is
    "id_bb_global_share_class_level": ("share_class_figi", "Share class FIGI", "string", "The FIGI of the share class "
                                       "the instrument belongs to, as given by the source.",
                                       ["id_bb_global_share_class_level"]),
}
_ABBREVIATIONS = (  # two-word entries first: the longest match from the left wins
    ("px_bps", "price to book"), ("net_gaap", "GAAP net income"), ("esp_gaap", "GAAP earnings per share"),
    ("div_yld", "dividend yield"), ("net_income", "net income"), ("net_debt", "net debt"),
    ("gross_margin", "gross margin"), ("eps", "earnings per share"), ("bps", "book value per share"),
    ("dps", "dividend per share"), ("capex", "capital expenditure"), ("ebitda", "EBITDA"), ("ebit", "EBIT"),
    ("ev", "enterprise value"), ("pe", "price to earnings"), ("roe", "return on equity"), ("opp", "operating profit"),
    ("gaap", "GAAP"))
_CHANGE = re.compile(r"^(?P<base>.+)_(?P<n>\d+)_(?P<unit>week|month)_percent_change$")


def _estimate_phrase(tokens: list[str]) -> str:
    phrase, i = [], 0
    while i < len(tokens):
        for abbreviation, words_ in _ABBREVIATIONS:
            size = abbreviation.count("_") + 1
            if "_".join(tokens[i:i + size]) == abbreviation:
                phrase.append(words_)
                i += size
                break
        else:
            phrase.append(tokens[i])
            i += 1
    return " ".join(phrase)


def _security_master_element(name: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """A new element for a security master column the rule knows by name (None for any other column)."""
    snake = "_".join(re.findall(r"[a-z0-9]+", name.lower()))
    if snake in _PLAIN_COLUMNS:
        key, label, data_type, definition, aliases = _PLAIN_COLUMNS[snake]
        domain = "security_master" if "security_master" in data.get("domains", []) else data.get("source_domain")
        return {"key": key, "name": label, "domain": domain, "data_type": data_type, "definition": definition,
                "aliases": aliases, "unit": None}
    if not snake.startswith("best_") or len(snake) <= 5:
        return None
    rest, change = snake[5:].replace("best_", ""), None
    found = _CHANGE.match(rest)
    if found:
        rest, change = found["base"], (int(found["n"]), found["unit"])
    phrase = _estimate_phrase(rest.split("_"))
    where = f"as given by {data.get('source_name')} (column {name})."
    if change is None:
        label = f"Best {phrase} estimate"
        definition = f"Consensus estimate of {phrase}, {where}"
    else:
        span = f"{change[0]} {change[1]}{'' if change[0] == 1 else 's'}"
        label = f"Best {phrase} estimate, change over {span}"
        definition = f"Change in the consensus estimate of {phrase} over {span}, {where}"
    # an estimate is a number even when the file holds text placeholders in the column
    return {"key": snake, "name": label, "domain": "estimates", "data_type": "decimal", "definition": definition,
            "aliases": [], "unit": None}


def glossary_builder(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 5 plan, assumption 16. Per column: one candidate scoring 0.5 or more whose type fits is the
    column under another name (same_as); two or more: nothing (step 06 chooses); none: a new element keyed
    and named from the column's words, typed from its DuckDB family, in the source's main domain.
    Phase 7.8 (task 6.1): a column of the security master that no element already is by name (no candidate
    scores 1.0) gets its plain-word element first (_security_master_element)."""
    answers = []
    for column in data.get("columns", []):
        name = column["name"]
        fitting = [c for c in column.get("candidates", []) if c["score"] >= 0.5 and c["type_fits"]]
        answer = {"column": name, "same_as": None, "new_element": None}
        known = (None if any(c["score"] == 1.0 for c in column.get("candidates", []))
                 else _security_master_element(name, data))
        if known is not None:
            answer.update(new_element=known, reason=f"No element has the meaning of '{name}'; "
                                                    f"proposed as {known['name']}.")
        elif len(fitting) == 1:
            answer.update(same_as=fitting[0]["key"], reason=f"'{name}' reads like {fitting[0]['name']}.")
        elif fitting:
            answer["reason"] = f"'{name}' could be any of {len(fitting)} elements; the data steward chooses."
        else:
            words = re.findall(r"[a-z0-9]+", name.lower())
            key = "_".join(words)
            key = key if key[:1].isalpha() else f"col_{key}"
            label = " ".join(words).capitalize()
            answer["new_element"] = {
                "key": key, "name": label, "domain": data.get("source_domain"), "data_type": _family(column.get("type")),
                "definition": f"{label}: column {name} of {data.get('source_name')}. To be confirmed by the glossary owner.",
                "aliases": []}
            answer["reason"] = f"No glossary element reads like '{name}'."
        answers.append(answer)
    return {"answers": answers}


def mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 5 plan, assumption 33, over the candidates whose type fits: the one scoring 1.0; else the
    spec's hinted one; else every one scoring 0.5 or more (none, one, or a tie), best first."""
    answers = []
    for column in data.get("columns", []):
        fitting = [c for c in column.get("candidates", []) if c["type_fits"]]
        exact = [c for c in fitting if c["score"] == 1.0]
        hinted = [c for c in fitting if c["from_hint"]]
        if len(exact) == 1:
            chosen, reason = exact, "The column's name is this element's name or alias."
        elif hinted:
            chosen, reason = hinted[:1], "The source's spec names this element and its type fits."
        else:
            chosen = [c for c in fitting if c["score"] >= 0.5]
            reason = ("No candidate reads like the column with a fitting type." if not chosen else
                      "The column reads like this element." if len(chosen) == 1 else
                      "The column reads like each of these; the data steward chooses.")
        answers.append({"column": column["name"], "elements": [c["key"] for c in chosen], "reason": reason})
    return {"answers": answers}


def rule_recommender(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 6 plan, assumption 13: one rule per template offered (each element's, then the feed's), the SQL as
    the template wrote it. The verdict, the reason and the back-test are left for code to fill."""
    offers = [o for element in data.get("elements", []) for o in element.get("templates", [])]
    offers += data.get("feed_templates", [])
    return {"rules": [{"rule_key": o["rule_key"], "description": o["description"], "sql": o["sql"],
                       "element_keys": o["element_keys"], "template": o["template"]} for o in offers]}


def review_summariser(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 6 plan, assumption 23: a summary built from the facts in the input, naming every unmapped column,
    every rejected glossary proposal and every rule. Pure: the same facts give the same words."""
    mapped = [f"{m['source_field']} as {m['element_key']}" for m in data.get("mapped", [])]
    unmapped = data.get("unmapped_columns", [])
    rejected = [r["source_field"] for r in data.get("rejected_glossary", [])]
    rules = data.get("rules", [])
    load = data.get("test_load", {})
    parts = [f"Feed {data.get('feed_code')} ({data.get('source_name')}) loaded {load.get('rows', 0)} test rows through "
             f"{len(load.get('stages', []))} stages.",
             f"It maps {len(mapped)} column(s): {', '.join(mapped) or 'none'}."]
    parts.append(f"{len(unmapped)} column(s) are not mapped and will not be loaded: {', '.join(unmapped)}."
                 if unmapped else "Every column of the file is mapped.")
    if rejected:
        parts.append(f"The glossary owner rejected proposals for: {', '.join(rejected)}.")
    parts.append(f"{len(rules)} rule(s) apply: {', '.join(r['rule_key'] for r in rules) or 'none'}.")
    risks = [f"Column {c} is not loaded." for c in unmapped] + [f"Glossary proposal for {c} was rejected." for c in rejected]
    flags = load.get("flags", {})
    risks += [f"Rule {key} flagged {count} row(s) in the test load." for key, count in sorted(flags.items()) if count]
    pending = data.get("pending", {})
    if any(pending.values()):
        risks.append("Proposals still wait: " + ", ".join(f"{n} {k}" for k, n in pending.items() if n) + ".")
    return {"summary": " ".join(parts), "highlights": [f"{len(mapped)} column(s) mapped, {len(rules)} rule(s)."],
            "risks": risks}


def transformation(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 7.8, task 4.3: per mapped column, from the facts code found. Placeholders found: placeholder_to_null with
    those spellings. A text date column mapped to a date element: parse_date with the detected format (confidence 0.6
    when the format is ambiguous, so a person checks it), after the placeholder step. Nothing else: no steps."""
    answers = []
    chosen = {(a["action"], c) for a in data.get("profile_actions", []) for c in a.get("columns", [])}
    decided = bool(data.get("profile_actions_decided"))  # 7.12: the profile step proposed actions; only a selected one counts
    refused = {(r["source_field"], op) for r in data.get("rejected", []) for op in r.get("ops", [])}  # 7.22, T5
    for column in data.get("columns", []):
        steps: list[dict[str, Any]] = []
        parts: list[str] = []
        confidence = 0.95
        name = column["source_field"]
        if column.get("placeholder_count") and column.get("placeholder_values") and (name, "placeholder_to_null") not in refused and (
                not decided or ("placeholder_to_null", name) in chosen):
            steps.append({"op": "placeholder_to_null", "values": list(column["placeholder_values"])})
            parts.append(f"{column['placeholder_count']} cell(s) hold a placeholder "
                         f"({', '.join(column['placeholder_values'])}), so they become empty")
        if column.get("text_date_format") and column.get("element_type") == "date" and (name, "parse_date") not in refused and (
                not decided or ("parse_date", name) in chosen):
            steps.append({"op": "parse_date", "format": column["text_date_format"]})
            ambiguous = bool(column.get("date_format_ambiguous"))
            parts.append(f"the text dates are read as {column['text_date_format']}"
                         + (" (ambiguous: a person must check the format)" if ambiguous else ""))
            if ambiguous:
                confidence = 0.6
        reason = f"{column['source_field']}: " + "; ".join(parts) + "." if parts else "Nothing to clean in this column."
        answers.append({"source_field": column["source_field"], "steps": steps, "reason": reason,
                        "confidence": confidence})
    return {"columns": answers}


TRANSFORM_ORDER = ("trim", "placeholder_to_null", "parse_date", "cast", "rename")


def _minor_currency(pattern: str, elements: list[str]) -> bool:
    """7.42: every element of the group is a currency (its key says so) and the pattern is letter codes (a run of capitals
    is A, core/engine/pattern.py), one at least with its last letter in lower case ("A | Aa | A": USd, the minor unit)."""
    parts = pattern.split(" | ")
    return (len(parts) == len(elements) > 0 and all("currency" in e or "crncy" in e for e in elements)
            and all(p in ("A", "Aa", "<empty>") for p in parts) and "Aa" in parts)


def exception_fix(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 7.14 (plan, assumption 18), from the pattern only: a one-column pattern with spaces at the ends is a trim of
    that column (added to its current steps); a pattern that starts with a minus and a digit is a waiver (negative
    values are real); 7.42: a currency code in the minor unit (USd) is a waiver too; anything else is referred to the
    provider. A fix a person rejected for the group: none."""
    fixes = []
    for group in data.get("groups", []):
        pattern, fields = group["pattern"], group.get("source_fields", {})
        elements = group.get("elements", [])
        field = fields.get(elements[0]) if len(elements) == 1 else None
        if field and pattern != pattern.strip(" "):
            current = list(group.get("transformations", {}).get(field, []))
            steps = sorted([*(s for s in current if s.get("op") != "trim"), {"op": "trim"}],
                           key=lambda s: TRANSFORM_ORDER.index(s["op"]))
            fix = {"action": "transformation", "source_field": field, "steps": steps, "confidence": 0.9,
                   "reason": f"{field} has spaces at the ends of {group['exceptions']} value(s); trimming them fixes the rule."}
        elif pattern.startswith("-9"):
            fix = {"action": "waive", "confidence": 0.7,
                   "reason": f"{group['exceptions']} negative value(s): credits or corrections are real for this field."}
        elif _minor_currency(pattern, elements):
            fix = {"action": "waive", "confidence": 0.7,
                   "reason": f"{group['exceptions']} currency code(s) end in a lower-case letter (as USd or GBp): the price is "
                             "quoted in the minor unit, cents or pence, which is real for this field."}
        else:
            fix = {"action": "refer", "confidence": 0.6,
                   "reason": f"Only the provider can say whether the {group['exceptions']} value(s) shaped {pattern} are right."}
        if fix["action"] in group.get("rejected_before", []):
            fix = {"action": "none", "confidence": 0.5, "reason": "A person rejected this fix before; no other fits."}
        fixes.append({"group_key": group["group_key"], **fix})
    return {"fixes": fixes}


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def report_summariser(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 7.15: a few sentences built only from the numbers the input holds (so the figure check always passes):
    the loads and how they ended, the trust score, what needs attention."""
    n = data["numbers"]
    t, e = n["totals"], n["exceptions"]
    parts = [f"Between {n['period']['start']} and {n['period']['end']}: {_count(t['loads'], 'load')}, "
             f"{t['released']} released, {t['held']} held, {t['failed']} failed."]
    if t.get("average_trust_score") is not None:
        parts.append(f"The average trust score was {t['average_trust_score']}.")
    if e["open_now"] or e["waiting_for_owner"]:
        parts.append(f"{_count(e['open_now'], 'exception group')} are open and {e['waiting_for_owner']} wait for the data owner.")
    if n["patterns"]:
        parts.append(f"{_count(len(n['patterns']), 'recurring pattern')} need a look.")
    if n["referred_groups"]:
        parts.append(f"{_count(len(n['referred_groups']), 'group')} referred to the provider.")
    if n.get("decisions"):
        parts.append(f"You approved {n['decisions']['approved']} and rejected {n['decisions']['rejected']}.")
    return {"narrative": " ".join(parts)}


def _day(value: Any) -> str:
    """The date of an ISO timestamp as the evidence holds it (2026-11-24T08:00:00+00:00 -> 2026-11-24)."""
    return str(value)[:10]


def _failures(ev: dict[str, Any]) -> list[str]:
    """The log lines of the stages that failed, as the evidence holds them."""
    return [line for s in ev.get("stages", []) if s.get("status") == "failed" for line in s.get("log", [])]


def defect_drafter(data: dict[str, Any]) -> dict[str, Any]:
    """Phase 7.25: the title and description of a defect, built only from the facts the evidence holds, so a figure the
    evidence does not hold is never written."""
    kind, feed, rule, ev = data["source_kind"], data.get("feed_code") or "the feed", data.get("rule_key"), data.get("evidence") or {}
    facts: list[str] = []
    if kind == "exception_group":
        n, pattern = ev.get("rows_flagged"), ev.get("pattern")
        title = f"{ev.get('rule_key') or rule} flags {_count(n, 'row')} of {feed} (pattern {pattern})"
        if ev.get("description"):
            facts.append(str(ev["description"]))
        facts.append(f"{_count(n, 'row')} were flagged in the load received {_day(ev.get('received_at'))} "
                     f"(code version {ev.get('code_version')}), value pattern {pattern}.")
        facts.append(f"First seen {_day(ev.get('first_seen'))}, {_count(ev.get('age_days'), 'day')} ago.")
        facts += [f"Sample row {s['row_number']}: " + ", ".join(f"{k}={v}" for k, v in s.get("values", {}).items())
                  for s in ev.get("samples", [])[:2]]
    elif kind in ("held_load", "failed_load"):
        status = str(ev.get("status", "held")).replace("_", " ")
        when = f" received {_day(ev['received_at'])}" if ev.get("received_at") else ""
        title = (f"{feed}: the load{when} was {status}" if kind == "held_load"
                 else f"{feed}: a load{when} failed at {ev.get('failed_stage')}")
        facts.append(f"The load{when} is {status}.")
        if ev.get("trust_score") is not None:
            facts.append(f"At trust score {ev['trust_score']}, {ev.get('flagged_rows')} of {ev.get('rows')} rows were flagged.")
        if ev.get("failure"):
            facts.append(f"It failed at {ev.get('failed_stage')}: {ev['failure']}")
        if ev.get("arrival_outcome"):
            facts.append(f"Step 12 said {str(ev['arrival_outcome']).replace('_', ' ')}.")
    elif kind == "pipeline_run":
        outcome = str(ev.get("outcome", "")).replace("_", " ")
        title = f"{feed}: the code pipeline {outcome}"
        facts.append(f"The pipeline run {outcome}.")
        facts += _failures(ev)
    elif kind == "delivery":
        if "missed" in ev:
            title = f"{feed} missed {ev.get('count')} deliveries in {ev.get('window_days')} days"
            facts.append(f"{_count(ev.get('count'), 'expected delivery').replace('deliverys', 'deliveries')} did not come in the last "
                         f"{ev.get('window_days')} days: " + ", ".join(_day(m["due_at"]) for m in ev["missed"]) + ".")
        else:
            title = f"{feed}: the delivery due {_day(ev.get('due_at'))} was {ev.get('status')}"
            facts.append(f"The delivery expected at {str(ev.get('due_at'))[:16].replace('T', ' ')} was {ev.get('status')} "
                         f"(schedule version {ev.get('schedule_version')}, grace {ev.get('grace_minutes')} minutes).")
    elif kind == "drift_finding":
        finding = str(ev.get("finding", "")).replace("_", " ")
        title = f"{feed}: {ev.get('column')}, {finding}"
        facts.append(f"The latest drifted delivery of {feed} has a {finding}: {ev.get('column')}.")
        if ev.get("was") is not None:
            facts.append(f"It was {ev['was']} and is {ev.get('now')}.")
    elif kind == "provider_referral":
        title = f"{feed} sent {ev.get('rule_key') or rule} values the provider must correct (pattern {ev.get('pattern')})"
        facts.append(f"Referred to the provider by {ev.get('decided_by')}: {ev.get('reason')}")
    elif kind == "recurring_pattern":
        title = f"{ev.get('rule_key') or rule} keeps failing in {feed} ({ev.get('dimension')} {ev.get('value')})"
        facts.append(f"It failed in {ev.get('failing_loads')} of {ev.get('loads_in_window')} loads on the same "
                     f"{str(ev.get('dimension', '')).replace('_', ' ')} ({ev.get('value')}).")
        facts.append("Dates: " + ", ".join(str(d.get("received_on")) for d in ev.get("dates", [])) + ".")
    elif kind == "rule_failure":
        n = ev.get("consecutive_loads")
        title = f"{ev.get('rule_key') or rule} fails in {feed}, {n} loads in a row"
        facts.append(f"It failed {n} loads in a row.")
        facts += [f"{x['received_on']}: {_count(x['flagged_rows'], 'row')} flagged." for x in ev.get("loads", [])]
    else:
        title = f"A data defect in {feed}"
        facts.append(f"Entered by {ev.get('entered_by', 'a person')}.")
    return {"title": title[:200], "description": " ".join(facts)[:4000]}


# ---- QueryBuilderAgent (phase 7.27, T2): a request and one product's dictionary to a QuerySpec. It reads only its input
# (never a database, never a fixture), uses a column only by its words, a text value only if the dictionary lists it, and puts
# every phrase it could not map into `notes`: it never makes up a filter. The agent's code checks the answer again.

_QB_TOKEN = re.compile(r"\d{4}-\d{2}-\d{2}(?:T[\d:]+)?|-?\d[\d,]*(?:\.\d+)?|[A-Za-z][A-Za-z0-9/._'-]*")
_QB_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?|\d{4}-\d{2}-\d{2}(?:T[\d:]+)?")
_QB_STOP = frozenset(
    "a an the all any of with and or for me my show list get give find want need i we please data stock security instrument "
    "company row record those that which have has having whose where is are be to only just also plus its their it".split())
_QB_CONNECTORS = frozenset("in from at by on within near across around for the a an".split())
_QB_LINKING = frozenset("is are be being".split())
_QB_NEGATORS = frozenset(("not", "excluding", "except", "without"))
_QB_COMPARATORS = sorted([
    (("greater", "than"), ">"), (("more", "than"), ">"), (("higher", "than"), ">"), (("bigger", "than"), ">"),
    (("above",), ">"), (("over",), ">"), (("exceeding",), ">"), (("exceeds",), ">"), (("after",), ">"),
    (("at", "least"), ">="), (("no", "less", "than"), ">="), (("since",), ">="),
    (("less", "than"), "<"), (("lower", "than"), "<"), (("fewer", "than"), "<"), (("below",), "<"), (("under",), "<"),
    (("before",), "<"),
    (("at", "most"), "<="), (("no", "more", "than"), "<="), (("until",), "<="),
    (("equals",), "="), (("equal", "to"), "="), (("between",), "between"),
    (("contains",), "contains"), (("containing",), "contains"), (("contain",), "contains"),
    (("starts", "with"), "starts_with"), (("starting", "with"), "starts_with"), (("begins", "with"), "starts_with"),
], key=lambda c: -len(c[0]))
_QB_SORT_WORDS = (("sorted", "by"), ("sort", "by"), ("ordered", "by"), ("order", "by"))


def _qb_stem(word: str) -> str:
    word = word.lower().removesuffix("'s")
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _qb_words(text: str) -> list[str]:
    """Stemmed words; a slash between letters joins them, so P/E and PE are the same word."""
    squashed = re.sub(r"(?<=[a-z0-9])/(?=[a-z0-9])", "", text.lower())
    return [_qb_stem(w) for w in re.findall(r"[a-z0-9]+", squashed)]


def _qb_find_column(words: list[str], meta: list[tuple[dict, list[str], list[str], set[str]]]) -> dict | None:
    if not words or all(w in _QB_STOP for w in words):
        return None
    best, best_score = None, 0
    for column, label, key, definition in meta:
        extra_label, extra_key = len(label) - len(words), len(key) - len(words)
        if words == label:
            score = 100
        elif words == key:
            score = 90
        elif set(words) <= set(label):
            score = 60 - extra_label
        elif set(words) <= set(key):
            score = 50 - extra_key
        elif set(words) <= definition:
            score = 10
        else:
            score = 0
        if score > best_score:
            best, best_score = column, score
    return best


def query_builder(data: dict[str, Any]) -> dict[str, Any]:
    request, columns = str(data["request"]), data["columns"]
    meta = [(c, _qb_words(c["label"]), _qb_words(c["key"].replace("_", " ")), set(_qb_words(c["definition"])))
            for c in columns]
    head, colon, tail = request.partition(":")
    # 7.42: "...: ticker, name, with a market cap above 100" -- a phrase after the colon that starts with "with" is a filter
    # phrase, read with the words before the colon
    kept = []
    for phrase in re.split(r"\s*,\s*", tail) if colon else []:
        if re.match(r"(?i)with\s", phrase):
            head = f"{head} {phrase}"
        else:
            kept.append(phrase)
    tail = ", ".join(kept)
    tokens = [{"start": m.start(), "end": m.end(), "raw": m.group(), "low": m.group().lower(),
               "stem": _qb_stem(m.group()) if not _QB_NUMBER.fullmatch(m.group()) else m.group().lower()}
              for m in _QB_TOKEN.finditer(head)]
    taken: set[int] = set()
    found: list[tuple[int, dict]] = []  # (the filter's first token, the filter)

    def column_for(first: int, last: int) -> dict | None:  # tokens[first:last] as a column
        if first < 0 or any(i in taken for i in range(first, last)):
            return None
        return _qb_find_column(_qb_words(" ".join(t["raw"] for t in tokens[first:last])), meta)

    def number_at(i: int) -> str | None:
        return tokens[i]["raw"].replace(",", "") if i < len(tokens) and _QB_NUMBER.fullmatch(tokens[i]["raw"]) else None

    def starts(i: int, words: tuple[str, ...]) -> bool:
        return [t["low"] for t in tokens[i:i + len(words)]] == list(words)

    sort: list[dict] = []
    for i in range(len(tokens)):  # "sorted by <column> [descending]"
        for words in _QB_SORT_WORDS:
            if not starts(i, words) or any(k in taken for k in range(i, i + len(words))):
                continue
            first = i + len(words)
            for n in (3, 2, 1):
                column = column_for(first, first + n) if first + n <= len(tokens) else None
                if column is not None:
                    end, direction = first + n, "asc"
                    for tail_words, d in ((("high", "to", "low"), "desc"), (("low", "to", "high"), "asc"),
                                          (("descending",), "desc"), (("desc",), "desc"),
                                          (("ascending",), "asc"), (("asc",), "asc")):
                        if starts(end, tail_words):
                            end, direction = end + len(tail_words), d
                            break
                    taken.update(range(i, end))
                    sort.append({"column": column["key"], "direction": direction})
                    break
            break

    for i in range(len(tokens)):  # "<column> above 20", "<column> between 1 and 5", "<column> contains acme"
        if i in taken:
            continue
        for words, op in _QB_COMPARATORS:
            if not starts(i, words) or any(k in taken for k in range(i, i + len(words))):
                continue
            after = i + len(words)
            if op == "between":
                low, join, high = number_at(after), tokens[after + 1]["low"] if after + 1 < len(tokens) else "", number_at(after + 2)
                value, value2, end = low, high, after + 3
                if low is None or high is None or join != "and":
                    break
            elif op in ("contains", "starts_with"):
                if after >= len(tokens) or tokens[after]["stem"] in _QB_STOP or number_at(after) is not None:
                    break
                value, value2, end = tokens[after]["raw"], None, after + 1
            else:
                value, value2, end = number_at(after), None, after + 1
                if value is None:
                    break
            before = i
            while before > 0 and tokens[before - 1]["low"] in _QB_LINKING:
                before -= 1
            for n in (3, 2, 1):
                column = column_for(before - n, before)
                if column is not None:
                    taken.update(range(before - n, end))
                    taken.update(range(before, i))
                    found.append((before - n, {"column": column["key"], "op": op, "value": value, "value2": value2,
                                               "values": []}))
                    break
            break

    hits: list[tuple[int, dict, str, str, int]] = []  # (first token, column, op, value, tokens used)

    def hit(i: int, n: int, column: dict, value: str) -> None:  # tokens[i:i + n] are the value of the column
        first, op = i, "="
        if i > 0 and tokens[i - 1]["low"] in _QB_NEGATORS and i - 1 not in taken:
            first, op = i - 1, "!="
        taken.update(range(first, i + n))
        label_words = set(_qb_words(column["label"]))
        for near in (first - 1, i + n):  # "sector Technology", "Technology sector"
            if 0 <= near < len(tokens) and near not in taken and tokens[near]["stem"] in label_words:
                taken.add(near)
        hits.append((first, column, op, value, n))

    # 7.42: the longest value of any column first, so "Information Technology" of one column wins over "Technology" of another
    listed = [(column, value, _qb_words(value)) for column in columns for value in column["values"]]
    for column, value, words in sorted(listed, key=lambda item: -len(item[1])):
        if not words or all(w in _QB_STOP for w in words):
            continue  # a value like "ALL" is also an ordinary word: never matched
        for i in range(len(tokens) - len(words) + 1):
            if [t["stem"] for t in tokens[i:i + len(words)]] != words or any(
                    k in taken for k in range(i, i + len(words))):
                continue
            hit(i, len(words), column, value)
            break
    # 7.42: one word that starts exactly one listed value of several words ("NASDAQ" for "NASDAQ GS") is that value
    for i, token in enumerate(tokens):
        if i in taken or token["stem"] in _QB_STOP or token["low"] in _QB_CONNECTORS or _QB_NUMBER.fullmatch(token["raw"]):
            continue
        starting = [(column, value) for column, value, words in listed if len(words) > 1 and words[0] == token["stem"]]
        if len(starting) == 1:
            hit(i, 1, *starting[0])
    by_column: dict[str, list[tuple[int, str]]] = {}
    for first, column, op, value, _ in sorted(hits, key=lambda h: h[0]):
        if op == "=":
            by_column.setdefault(column["key"], []).append((first, value))
        else:
            found.append((first, {"column": column["key"], "op": "!=", "value": value, "value2": None, "values": []}))
    for key, items in by_column.items():
        if len(items) == 1:
            found.append((items[0][0], {"column": key, "op": "=", "value": items[0][1], "value2": None, "values": []}))
        else:
            found.append((items[0][0], {"column": key, "op": "in", "value": None, "value2": None,
                                        "values": [v for _, v in items]}))

    notes: list[str] = []  # what is left over: runs of words (with the "in", "the" that lead into them) nothing used
    run: list[int] = []
    for i, token in enumerate([*tokens, None]):
        usable = token is not None and i not in taken and token["stem"] not in _QB_STOP or (
            token is not None and i not in taken and token["low"] in _QB_CONNECTORS)
        if usable:
            run.append(i)
            continue
        while run and tokens[run[-1]]["low"] in _QB_CONNECTORS:
            run.pop()
        if run:
            notes.append(f'Could not map: "{head[tokens[run[0]]["start"]:tokens[run[-1]]["end"]]}"')
        run = []

    chosen: list[str] = []
    for phrase in re.split(r"\s*(?:,|;|&|\band\b)\s*", tail) if colon else []:
        words = [w for w in _qb_words(phrase) if w not in ("show", "list")]
        if not phrase.strip() or not words:
            continue
        column = _qb_find_column(words, meta)
        if column is None:
            notes.append(f'Could not map column: "{phrase.strip()}"')
        elif column["key"] not in chosen:
            chosen.append(column["key"])
    return {"spec": {"columns": chosen or [c["key"] for c in columns],
                     "filters": [f for _, f in sorted(found, key=lambda item: item[0])], "sort": sort},
            "notes": notes}


# ---- RuleBuilderAgent (phase 7.38, T2): a person's words and a feed's mapped elements to a RuleSpec. It reads only its input,
# maps one sentence of eight known shapes, names a column only by the words of an element it was shown and another feed only as
# a listed reference, and puts anything else into `notes`: it never makes up a condition. The agent's code checks the answer.

_RB_NUMBER = r"-?\d+(?:\.\d+)?"
_RB_SHAPES = [(name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ("not_negative", r"(?P<col>.+?) is not negative"),
    ("between", rf"(?P<col>.+?) (?:is )?between (?P<a>{_RB_NUMBER}) and (?P<b>{_RB_NUMBER})"),
    ("at_least", r"(?P<col>.+?) is at least (?P<other>.+)"),
    ("one_row_per", r"one row per (?P<cols>.+)"),
    ("one_of", r"(?P<col>.+?) is one of (?P<vals>.+)"),
    ("present", r"(?P<col>.+?) must be present"),
    ("multiple_of", rf"(?P<col>.+?) is a multiple of (?P<n>{_RB_NUMBER})"),
    ("exists_in", r"(?P<col>.+?) exists in (?P<feed>[a-z][a-z0-9_]*)"),
    ("all_equal", r"(?P<cols>.+?) are all (?P<val>[^\s,]+)"),  # 7.42: "A, B and C are all USD"
)]


def _rb_prefix_column(words: list[str], meta: list[tuple[dict, list[str], list[str], set[str]]]) -> dict | None:
    """7.42: the one element whose name, key or definition has, for every word, a word that starts it or that it starts
    ("quote" and "quoted", "settlement" and "settle"); None when no element or several do."""
    def near(w: str, x: str) -> bool:
        return min(len(w), len(x)) >= 4 and (w.startswith(x) or x.startswith(w))

    wanted = [w for w in words if w not in _QB_STOP]
    found = [e for e, label, key, definition in meta
             if wanted and all(any(near(w, x) for x in {*label, *key, *definition}) for w in wanted)]
    return found[0] if len(found) == 1 else None


def _rb_condition(kind="value", column=None, op=None, value=None, value2=None, values=(), other_column=None, columns=(),
                  feed_code=None, element_key=None) -> dict[str, Any]:
    return {"kind": kind, "column": column, "op": op, "value": value, "value2": value2, "values": list(values),
            "other_column": other_column, "columns": list(columns), "feed_code": feed_code, "element_key": element_key}


def _rb_sentence(text: str) -> str:
    text = text.rstrip(".")
    return f"{text[:1].upper()}{text[1:]}." if text else ""


def rule_builder(data: dict[str, Any]) -> dict[str, Any]:
    request = str(data["request"])
    text = " ".join(request.split()).rstrip(".")
    meta = [(e, _qb_words(e["name"]), _qb_words(e["key"].replace("_", " ")), set(_qb_words(e["definition"])))
            for e in data["elements"]]

    def column(words: str) -> str | None:
        found = _qb_find_column(_qb_words(words), meta) or _rb_prefix_column(_qb_words(words), meta)
        return found["key"] if found else None

    def answer(condition: dict[str, Any], key: str) -> dict[str, Any]:
        return {"spec": {"combine": "all", "conditions": [condition]}, "rule_key": key, "description": _rb_sentence(text),
                "notes": []}

    for shape, pattern in _RB_SHAPES:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        found = match.groupdict()
        key = column(found["col"]) if "col" in found else None
        if shape == "not_negative" and key:
            return answer(_rb_condition(column=key, op=">=", value="0"), f"{key}_not_negative")
        if shape == "between" and key:
            a, b = found["a"], found["b"]
            return answer(_rb_condition(column=key, op="between", value=a, value2=b),
                          re.sub(r"[^a-z0-9]+", "_", f"{key}_between_{a}_and_{b}"))
        if shape == "at_least" and key:
            other = found["other"]
            if re.fullmatch(_RB_NUMBER, other):
                return answer(_rb_condition(column=key, op=">=", value=other), f"{key}_at_least_{other}".replace(".", "_"))
            other_key = column(other)
            if other_key:
                return answer(_rb_condition(kind="compare", column=key, op=">=", other_column=other_key),
                              f"{key}_at_least_{other_key}")
        if shape == "one_row_per":
            keys = [column(part) for part in re.split(r"\s*(?:,|\band\b)\s*", found["cols"]) if part.strip()]
            if keys and all(keys):
                return answer(_rb_condition(kind="one_row_per", columns=keys), "one_row_per_" + "_and_".join(keys))
        if shape == "one_of" and key:
            values = [v for v in re.split(r"\s*(?:,|\bor\b|\band\b)\s*", found["vals"]) if v]
            if values:
                return answer(_rb_condition(column=key, op="in", values=values), f"{key}_one_of_list")
        if shape == "present" and key:
            return answer(_rb_condition(column=key, op="not_null"), f"{key}_present")
        if shape == "multiple_of" and key:
            n = found["n"]
            return answer(_rb_condition(column=key, op="multiple_of", value=n),
                          f"{key}_in_whole_lots" if n == "100" else f"{key}_multiple_of_{n}".replace(".", "_"))
        if shape == "exists_in" and key:
            ref = next((r for r in data["references"]
                        if r["feed_code"] == found["feed"].lower() and r["element_key"] == key), None)
            if ref is not None:
                return answer(_rb_condition(kind="exists_in", column=key, feed_code=ref["feed_code"],
                                            element_key=ref["element_key"]), f"{key}_exists_in_{ref['feed_code']}")
        if shape == "all_equal":
            keys = [column(part) for part in re.split(r"\s*(?:,|\band\b)\s*", found["cols"]) if part.strip()]
            if len(keys) > 1 and all(keys) and len(set(keys)) == len(keys):
                value = found["val"]
                return {"spec": {"combine": "all",
                                 "conditions": [_rb_condition(column=k, op="=", value=value) for k in keys]},
                        "rule_key": re.sub(r"[^a-z0-9]+", "_", f"{'_'.join(keys)}_all_{value.lower()}"),
                        "description": _rb_sentence(text), "notes": []}
        break
    return {"spec": {"combine": "all", "conditions": []}, "rule_key": "", "description": _rb_sentence(text),
            "notes": [f'Could not map: "{request}"']}


RULES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "intent": intent,
    "source_discovery": source_discovery,
    "discovery_assistant": discovery_assistant,
    "profiler": profiler,
    "glossary_builder": glossary_builder,
    "mapping": mapping,
    "rule_recommender": rule_recommender,
    "review_summariser": review_summariser,
    "transformation": transformation,
    "exception_fix": exception_fix,
    "report_summariser": report_summariser,
    "defect_drafter": defect_drafter,
    "query_builder": query_builder,
    "rule_builder": rule_builder,
}
