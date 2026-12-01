"""QueryBuilderAgent (phase 7.27, T2; plan docs/plans/phase-7.27.md, sections 2.9, 2.10, 2.18 and 8).

A2, approver: the requester. It turns a request and one product's dictionary into a QuerySpec and nothing else: no SQL, no
column or value it was not shown. Code normalises the answer before a person sees it, so what is shown always compiles or says why not.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from agents.prompt_loader import PromptLibrary
from agents.query_builder import QueryBuilderAgent
from core.domain.query import ColumnBrief, Filter, ProductBrief, QueryBuilderInput, QueryBuilderOutput
from core.repositories.standard_records import StandardRecordRepository
from core.repositories.tables import ProposalLogEntry
from ports.llm.mock import MockProvider
from ports.llm.mock_rules import query_builder
from ports.storage.local import LocalBlobStore
from tests.stand_in_agents import FixedProvider
from tests.step_chains import end_read

ASKER = "dev-requester-4711"
DEMO = "Technology stocks with P/E above 20: ticker, name, sector, P/E"


def brief(key, label, data_type, definition="", values=()):
    return ColumnBrief(key=key, label=label, definition=definition or label, data_type=data_type, unit=None,
                       values=list(values))


COLUMNS = [
    brief("ticker", "Ticker", "string", "Exchange ticker symbol"),
    brief("name", "Short name", "string", "Company short name"),
    brief("sector", "Sector", "string", "Industry sector of the issuer", ["Energy", "Financials", "Healthcare", "Technology"]),
    brief("country", "Country", "string", "Country of risk", ["ALL"]),
    brief("pe", "P/E ratio", "decimal", "Price to earnings ratio"),
    brief("shares", "Shares outstanding", "integer", "Number of shares outstanding"),
    brief("listed", "Listed on", "date", "Date the security was listed"),
]


def asked(request, columns=COLUMNS):
    return QueryBuilderInput(request=request, product=ProductBrief(code="syn_security_master", name="Security master",
                                                                   description="Securities and their ratios."),
                             columns=columns, asked_by=ASKER)


def rule(request, columns=COLUMNS) -> dict:
    return query_builder(json.loads(asked(request, columns).model_dump_json()))


def filters_of(answer) -> list[tuple]:
    return [(f["column"], f["op"], f["value"], f["value2"], tuple(f["values"])) for f in answer["spec"]["filters"]]


# ---------------------------------------------------------------- the declaration and the privacy boundary

def test_the_agents_declaration():
    assert (QueryBuilderAgent.name, QueryBuilderAgent.prompt_id, QueryBuilderAgent.autonomy,
            QueryBuilderAgent.approver_roles) == ("QueryBuilderAgent", "query_builder", "A2", ("requester",))


def test_the_askers_id_is_never_part_of_what_the_model_is_sent_or_what_is_stored():
    agent_input = asked(DEMO)
    assert ASKER not in agent_input.model_dump_json() and "asked_by" not in agent_input.model_dump(mode="json")
    sent = PromptLibrary().get("query_builder").render(agent_input)
    assert all(ASKER not in m.text() and "asked_by" not in m.text() for m in sent)
    assert agent_input.asked_by == ASKER  # code still has it, for the proposal


def test_the_output_has_no_place_for_sql_and_refuses_an_operator_that_is_not_one():
    schema = json.dumps(QueryBuilderOutput.model_json_schema())
    assert "sql" not in schema.lower().replace("starts_with", "")
    bad = {"spec": {"columns": ["ticker"], "filters": [{"column": "pe", "op": "= 1 OR 1=1", "value": "1", "value2": None,
                                                         "values": []}], "sort": []}, "notes": []}
    with pytest.raises(ValidationError):
        QueryBuilderOutput.model_validate(bad)


# ---------------------------------------------------------------- the mock: deterministic, rule based, never inventing

def test_the_demo_request_becomes_the_expected_spec_with_no_note():
    answer = rule(DEMO)
    assert answer["spec"]["columns"] == ["ticker", "name", "sector", "pe"]
    assert filters_of(answer) == [("sector", "=", "Technology", None, ()), ("pe", ">", "20", None, ())]
    assert answer["spec"]["sort"] == [] and answer["notes"] == []


def test_adding_in_the_us_gives_a_visible_note_and_no_invented_filter():
    answer = rule("Technology stocks in the US with P/E above 20: ticker, name, sector, P/E")
    assert answer["notes"] == ['Could not map: "in the US"']
    assert filters_of(answer) == filters_of(rule(DEMO))  # the same two filters: nothing was made up for the US
    assert answer["spec"]["columns"] == ["ticker", "name", "sector", "pe"]


def test_the_mock_is_deterministic():
    assert json.dumps(rule(DEMO), sort_keys=True) == json.dumps(rule(DEMO), sort_keys=True)
    request = "Technology stocks in the US with P/E above 20: ticker"
    assert rule(request) == rule(request)


@pytest.mark.parametrize("request_text, columns, filters, notes", [
    ("Companies with P/E below 10: ticker", ["ticker"], [("pe", "<", "10", None, ())], []),
    ("pe ratio at least 12.5: ticker", ["ticker"], [("pe", ">=", "12.5", None, ())], []),
    ("shares between 100 and 500: ticker", ["ticker"], [("shares", "between", "100", "500", ())], []),
    ("shares more than 1,000: ticker", ["ticker"], [("shares", ">", "1000", None, ())], []),
    ("sector not Energy: ticker", ["ticker"], [("sector", "!=", "Energy", None, ())], []),
    ("Energy or Financials companies: ticker", ["ticker"], [("sector", "in", None, None, ("Energy", "Financials"))], []),
    ("TECHNOLOGY sector: ticker", ["ticker"], [("sector", "=", "Technology", None, ())], []),  # the hint, as written
    ("name contains acme: ticker", ["ticker"], [("name", "contains", "acme", None, ())], []),
    ("name starts with Al: ticker", ["ticker"], [("name", "starts_with", "Al", None, ())], []),
    ("listed after 2020-01-01: ticker", ["ticker"], [("listed", ">", "2020-01-01", None, ())], []),
    ("Healthcare stocks: ticker, sector", ["ticker", "sector"], [("sector", "=", "Healthcare", None, ())], []),
    ("price to earnings above 30: ticker", ["ticker"], [("pe", ">", "30", None, ())], []),  # a definition's words
])
def test_phrases_map_to_filters(request_text, columns, filters, notes):
    answer = rule(request_text)
    assert (answer["spec"]["columns"], filters_of(answer), answer["notes"]) == (columns, filters, notes)


def test_a_request_with_no_column_list_asks_for_every_column():
    assert rule("Technology stocks")["spec"]["columns"] == [c.key for c in COLUMNS]


def test_a_column_the_product_does_not_have_is_a_note_and_never_a_filter():
    answer = rule("Technology stocks with market cap above 5: ticker")
    assert [f[0] for f in filters_of(answer)] == ["sector"]
    assert answer["notes"] == ['Could not map: "market cap above 5"']


def test_a_requested_column_the_product_does_not_have_is_a_note():
    answer = rule("Technology stocks: ticker, dividend yield")
    assert answer["spec"]["columns"] == ["ticker"] and answer["notes"] == ['Could not map column: "dividend yield"']


def test_a_sort_request_is_a_sort_key():
    answer = rule("Technology stocks sorted by P/E descending: ticker, pe")
    assert answer["spec"]["sort"] == [{"column": "pe", "direction": "desc"}]
    assert rule("sorted by name: ticker")["spec"]["sort"] == [{"column": "name", "direction": "asc"}]


def test_a_listed_value_that_is_also_an_ordinary_word_is_never_matched():
    """Country lists "ALL" (as the demo file does); "all stocks" must not become Country = ALL."""
    assert filters_of(rule("all stocks: ticker")) == [] and rule("all stocks: ticker")["notes"] == []


def test_a_value_the_dictionary_does_not_list_is_not_matched():
    assert filters_of(rule("Utilities stocks: ticker")) == []  # not in Sector's values: no filter, only a note
    assert rule("Utilities stocks: ticker")["notes"] == ['Could not map: "Utilities"']


# ---------------------------------------------------------------- the agent: normalised, logged, proposed

@pytest.fixture
def blobs(tmp_path):
    return LocalBlobStore(tmp_path / "blob")


def run_agent(session, blobs, request=DEMO, provider=None, columns=COLUMNS):
    end_read(session)
    agent = QueryBuilderAgent(provider=provider or MockProvider(), blob_store=blobs)
    return agent.run(session, asked(request, columns))


def test_one_query_spec_proposal_for_the_requester_with_the_call_logged(db_session, blobs):
    run = run_agent(db_session, blobs)
    [proposal] = run.proposals
    assert (proposal.kind, proposal.required_approver_roles, proposal.autonomy, proposal.feed_id, proposal.requirement_id) == (
        "query_spec", ["requester"], "A2", None, None)
    payload = proposal.payload
    assert (payload["product_code"], payload["asked_by"], payload["request"]) == ("syn_security_master", ASKER, DEMO)
    assert payload["spec"]["columns"] == ["ticker", "name", "sector", "pe"] and payload["notes"] == []
    entry = db_session.get(ProposalLogEntry, run.log_id)
    assert (entry.agent_name, entry.prompt_id, entry.prompt_version, entry.provider) == (
        "QueryBuilderAgent", "query_builder", "v1", "mock")
    stored = blobs.get(entry.input_ref).decode()
    assert ASKER not in stored and "Technology" in stored  # the input as stored: the request and the dictionary, not the asker


def provider_saying(spec: dict, notes=()):
    return FixedProvider({"spec": spec, "notes": list(notes)})


def flt(column, op, value=None, value2=None, values=()):
    return {"column": column, "op": op, "value": value, "value2": value2, "values": list(values)}


def proposed(session, blobs, spec, request="anything"):
    run = run_agent(session, blobs, request, provider_saying(spec))
    return run.proposals[0].payload


def test_a_column_the_model_made_up_is_dropped_and_said(db_session, blobs):
    payload = proposed(db_session, blobs, {"columns": ["ticker", "ghost"], "filters": [flt("phantom", "=", "x")],
                                           "sort": [{"column": "nope", "direction": "asc"}]})
    assert payload["spec"] == {"columns": ["ticker"], "filters": [], "sort": []}
    assert len(payload["notes"]) == 3 and all(n.startswith("Could not use") for n in payload["notes"])
    assert any("ghost" in n for n in payload["notes"]) and any("phantom" in n for n in payload["notes"])


def test_an_operator_the_type_does_not_allow_or_a_value_that_does_not_cast_is_dropped_and_said(db_session, blobs):
    payload = proposed(db_session, blobs, {"columns": ["ticker"], "filters": [
        flt("sector", ">", "5"), flt("pe", ">", "20; DROP TABLE standard_records"), flt("pe", ">", "20")], "sort": []})
    assert [f["value"] for f in payload["spec"]["filters"]] == ["20"]  # only the last filter was usable
    assert len(payload["notes"]) == 2
    assert any("Sector" in n and "not allowed" in n for n in payload["notes"])
    assert any("P/E ratio" in n for n in payload["notes"])


def test_a_stray_field_the_operator_does_not_use_is_cleared_not_refused(db_session, blobs):
    payload = proposed(db_session, blobs, {"columns": ["ticker"], "filters": [
        flt("pe", ">", "20", value2="30", values=["1"]), flt("name", "is_null", value="x")], "sort": []})
    assert payload["spec"]["filters"] == [flt("pe", ">", "20"), flt("name", "is_null")]
    assert payload["notes"] == []


def test_when_nothing_usable_is_left_every_column_is_offered(db_session, blobs):
    payload = proposed(db_session, blobs, {"columns": ["ghost"], "filters": [], "sort": []})
    assert payload["spec"]["columns"] == [c.key for c in COLUMNS]
    assert any("every column" in n for n in payload["notes"])


def test_the_filters_and_notes_are_capped_so_a_flood_cannot_reach_a_person(db_session, blobs):
    many = [flt("pe", ">", str(i)) for i in range(30)]
    payload = proposed(db_session, blobs, {"columns": ["ticker"], "filters": many, "sort": []})
    assert len(payload["spec"]["filters"]) == 10 and len(payload["notes"]) <= 10


def test_a_model_that_is_down_writes_nothing(db_session, blobs):
    from ports.llm.base import LLMUnavailable

    before = db_session.execute(text("SELECT count(*) FROM proposals")).scalar_one()
    with pytest.raises(LLMUnavailable):
        run_agent(db_session, blobs, provider=FixedProvider(error=LLMUnavailable("down")))
    assert db_session.execute(text("SELECT count(*) FROM proposals")).scalar_one() == before


# ---------------------------------------------------------------- the dictionary's hint values

@pytest.fixture
def stored(db_session):
    db_session.execute(text('CREATE TEMP TABLE standard_records (load_id uuid, row_number int, "values" jsonb)'))
    load = "00000000-0000-0000-0000-0000000000aa"

    def put(n, **values):
        db_session.execute(text("INSERT INTO standard_records VALUES (CAST(:l AS uuid), :n, CAST(:v AS jsonb))"),
                           {"l": load, "n": n, "v": json.dumps(values)})

    for n in range(1, 31):
        put(n, sector=["Technology", "Energy", "Financials"][n % 3], id=f"id-{n}", long="x" * 41,
            bucket=f"b{n % 21}", qty=n, note=None if n % 2 else "")
    return load


def test_hints_are_the_few_distinct_short_values_of_a_text_column_and_nothing_else(db_session, stored):
    hints = StandardRecordRepository(db_session).low_cardinality_values(
        stored, ["sector", "id", "long", "bucket", "qty", "missing"])
    assert hints == {"sector": ["Energy", "Financials", "Technology"]}  # 30 ids, 41-character values, 21 values: none
    twenty = StandardRecordRepository(db_session).low_cardinality_values(stored, ["bucket"], max_values=21)
    assert len(twenty["bucket"]) == 21


# ---------------------------------------------------------------- never executed raw

def test_a_spec_with_sql_in_a_value_is_only_ever_data(db_session, blobs):
    payload = proposed(db_session, blobs, {"columns": ["ticker"], "filters": [flt("name", "=", "x'; DROP TABLE proposals; --")],
                                           "sort": []})
    assert payload["spec"]["filters"][0]["value"] == "x'; DROP TABLE proposals; --"  # a string: the compiler binds it
    assert db_session.execute(text("SELECT count(*) FROM proposals")).scalar_one() >= 1


def test_the_filter_model_is_the_one_the_compiler_takes():
    assert Filter(column="pe", op=">", value="1", value2=None, values=[]).op == ">"
