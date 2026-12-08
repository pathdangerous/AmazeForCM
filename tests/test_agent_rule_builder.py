"""Phase 7.38, T2: the RuleBuilderAgent (A2, prompt rule_builder.v1; plan docs/plans/phase-7.38.md, section 5).

It turns a person's words and the feed's mapped elements into a RuleSpec, a suggested rule key and a description, and nothing
else: no SQL anywhere in its schema, no element it was not shown. Code normalises the answer before a person sees it (a condition
that does not compile is dropped and said in the notes). The mock maps eight phrases deterministically; anything else is a note.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from agents.prompt_loader import PromptLibrary
from agents.rule_builder import RuleBuilderAgent
from core.domain.rule_spec import ElementBrief, RuleBuilderInput, RuleBuilderOutput, RuleSpec
from core.domain.rules import RuleReference
from core.repositories.errors import NotAnApprover
from core.repositories.tables import ProposalLogEntry, ProposalRow
from ports.config import Settings
from ports.identity.base import User
from ports.llm.mock import MockProvider
from ports.llm.mock_rules import rule_builder
from ports.storage.local import LocalBlobStore
from tests.stand_in_agents import FixedProvider
from tests.step_chains import end_read

ASKER = "dev-data-steward"
BONDS = RuleReference(feed_code="syn_bond_reference", element_key="isin")


def element(key, name, data_type, values=()):
    return ElementBrief(key=key, name=name, definition=f"The {name.lower()}.", data_type=data_type, unit=None,
                        values=list(values))


ELEMENTS = [
    element("isin", "ISIN", "string"), element("price_date", "Price date", "date"),
    element("close_price", "Close price", "decimal"), element("high_price", "High price", "decimal"),
    element("low_price", "Low price", "decimal"), element("volume", "Volume", "integer"),
    element("currency", "Currency", "string"), element("issuer_name", "Issuer name", "string"),
    element("lot_size", "Lot size", "integer"),
]


def asked(request, elements=ELEMENTS, references=(BONDS,)) -> RuleBuilderInput:
    return RuleBuilderInput(request=request, feed_code="syn_feed", feed_name="A feed", elements=elements,
                            references=list(references), asked_by=ASKER, feed_id=uuid4())


def mock(request, **kw) -> dict:
    return rule_builder(json.loads(asked(request, **kw).model_dump_json()))


def c(kind="value", column=None, op=None, value=None, value2=None, values=(), other_column=None, columns=(),
      feed_code=None, element_key=None) -> dict:
    return {"kind": kind, "column": column, "op": op, "value": value, "value2": value2, "values": list(values),
            "other_column": other_column, "columns": list(columns), "feed_code": feed_code, "element_key": element_key}


# ---------------------------------------------------------------- the declaration and the privacy boundary


def test_the_agents_declaration():
    assert (RuleBuilderAgent.name, RuleBuilderAgent.prompt_id, RuleBuilderAgent.autonomy,
            RuleBuilderAgent.approver_roles) == ("RuleBuilderAgent", "rule_builder", "A2", ("data_steward",))


def test_who_asked_and_the_feed_id_are_never_sent_or_stored():
    agent_input = asked("volume is not negative")
    dumped = agent_input.model_dump_json()
    assert ASKER not in dumped and str(agent_input.feed_id) not in dumped
    assert "asked_by" not in agent_input.model_dump(mode="json") and "feed_id" not in agent_input.model_dump(mode="json")
    sent = PromptLibrary().get("rule_builder").render(agent_input)
    assert all(ASKER not in m.text() and "asked_by" not in m.text() for m in sent)


def test_the_output_has_no_place_for_sql_and_refuses_an_operator_that_is_not_one():
    schema = json.dumps(RuleBuilderOutput.model_json_schema()).lower()
    assert "sql" not in schema and "select" not in schema
    bad = {"spec": {"combine": "all", "conditions": [c(column="volume", op="> 0 OR 1=1", value="1")]},
           "rule_key": "x", "description": "x", "notes": []}
    with pytest.raises(ValidationError):
        RuleBuilderOutput.model_validate(bad)


def test_the_prompt_says_no_sql_and_names_the_null_policy():
    text = " ".join(m.text() for m in PromptLibrary().get("rule_builder").render(asked("volume is not negative")))
    assert "no sql" in text.lower() and "must be present" in text and "notes" in text


# ---------------------------------------------------------------- the mock's eight phrases


PHRASES = [
    ("volume is not negative", "all", [c(column="volume", op=">=", value="0")], "volume_not_negative"),
    ("close price between 0 and 10000", "all", [c(column="close_price", op="between", value="0", value2="10000")],
     "close_price_between_0_and_10000"),
    ("high is at least low", "all", [c(kind="compare", column="high_price", op=">=", other_column="low_price")],
     "high_price_at_least_low_price"),
    ("one row per isin and price date", "all", [c(kind="one_row_per", columns=("isin", "price_date"))],
     "one_row_per_isin_and_price_date"),
    ("currency is one of USD, EUR, GBP", "all", [c(column="currency", op="in", values=("USD", "EUR", "GBP"))],
     "currency_one_of_list"),
    ("issuer name must be present", "all", [c(column="issuer_name", op="not_null")], "issuer_name_present"),
    ("lot size is a multiple of 100", "all", [c(column="lot_size", op="multiple_of", value="100")], "lot_size_in_whole_lots"),
    ("isin exists in syn_bond_reference", "all",
     [c(kind="exists_in", column="isin", feed_code="syn_bond_reference", element_key="isin")],
     "isin_exists_in_syn_bond_reference"),
]


@pytest.mark.parametrize("request_, combine, conditions, key", PHRASES)
def test_each_mock_phrase_gives_the_expected_spec(request_, combine, conditions, key):
    answer = mock(request_)
    assert answer["spec"] == {"combine": combine, "conditions": conditions}
    assert answer["rule_key"] == key and answer["notes"] == []
    assert answer["description"][0].isupper() and answer["description"].endswith(".")
    RuleBuilderOutput.model_validate(answer)  # the mock answers in the agent's own schema


@pytest.mark.parametrize("request_", ["Volume is not negative.", "  volume   is not negative "])
def test_case_spaces_and_a_full_stop_do_not_matter(request_):
    assert mock(request_)["spec"]["conditions"] == [c(column="volume", op=">=", value="0")]


@pytest.mark.parametrize("request_", ["prices should look sensible", "volume is lovely", "the moon is not negative",
                                      "isin exists in syn_unknown_feed", "volume is a multiple of lots"])
def test_a_phrase_it_cannot_map_is_a_note_never_a_condition(request_):
    answer = mock(request_)
    assert answer["spec"]["conditions"] == []
    assert answer["notes"] == [f'Could not map: "{request_}"']


def test_the_mock_uses_only_the_elements_it_is_shown():
    answer = mock("volume is not negative", elements=[e for e in ELEMENTS if e.key != "volume"])
    assert answer["spec"]["conditions"] == [] and answer["notes"]


# ---------------------------------------------------------------- code normalises the answer


def agent_for(tmp_path, provider=None) -> RuleBuilderAgent:
    return RuleBuilderAgent(provider=provider or MockProvider(), blob_store=LocalBlobStore(tmp_path / "blob"))


def test_a_condition_that_does_not_compile_is_dropped_and_said_in_a_note(tmp_path):
    output = RuleBuilderOutput.model_validate({
        "spec": {"combine": "any", "conditions": [
            c(column="volume", op=">=", value="0"),
            c(column="nope", op="not_null"),
            c(column="currency", op="multiple_of", value="2"),
            c(column="volume", op="=", value="many"),
            c(kind="exists_in", column="isin", feed_code="syn_other", element_key="isin"),
            c(column="volume", op="not_null", value="stray"),  # a field the operator does not use is cleared, not refused
        ]},
        "rule_key": "Volume: Not Negative!", "description": "  Volume is not negative.  ", "notes": ["  kept  "]})
    [proposal] = agent_for(tmp_path).to_proposals(asked("volume is not negative"), output)
    payload = proposal.payload
    assert proposal.kind == "rule_spec" and proposal.feed_id is None
    assert RuleSpec.model_validate(payload["spec"]).conditions == [
        RuleSpec.model_validate({"combine": "all", "conditions": [c(column="volume", op=">=", value="0")]}).conditions[0],
        RuleSpec.model_validate({"combine": "all", "conditions": [c(column="volume", op="not_null")]}).conditions[0]]
    assert payload["spec"]["combine"] == "any"
    assert payload["rule_key"] == "volume_not_negative" and payload["description"] == "Volume is not negative."
    assert payload["notes"][0] == "kept" and len(payload["notes"]) == 5
    assert any('"nope"' in n for n in payload["notes"]) and any("multiple_of" in n for n in payload["notes"])
    assert any("syn_other" in n for n in payload["notes"])
    assert payload["asked_by"] == ASKER and payload["feed_code"] == "syn_feed" and payload["request"]


def test_elements_cut_from_the_input_are_said_in_a_note(tmp_path):
    output = RuleBuilderOutput.model_validate({"spec": {"combine": "all", "conditions": []}, "rule_key": "x",
                                               "description": "x", "notes": []})
    agent_input = asked("anything").model_copy(update={"elements_cut": 20})
    assert "elements_cut" not in agent_input.model_dump(mode="json")  # code's, never the model's
    [proposal] = agent_for(tmp_path).to_proposals(agent_input, output)
    assert proposal.payload["notes"] == ["Only the first 100 mapped columns were offered to the agent; 20 were left out."]


@pytest.mark.parametrize("key, expected", [("", "described_rule"), ("123", "described_rule"), ("__", "described_rule"),
                                           ("Close-Price  ok", "close_price_ok")])
def test_the_suggested_key_is_made_snake_case_or_falls_back(tmp_path, key, expected):
    output = RuleBuilderOutput.model_validate({"spec": {"combine": "all", "conditions": []}, "rule_key": key,
                                               "description": "", "notes": []})
    [proposal] = agent_for(tmp_path).to_proposals(asked("anything"), output)
    assert proposal.payload["rule_key"] == expected and proposal.payload["description"] == "Anything."


# ---------------------------------------------------------------- the step: input, the logged call, sample values


@pytest.fixture
def feed(db_session, glossary):
    from tests.configured import loadable_feed

    feed_id, _ = loadable_feed(db_session, "syn_describe")
    return feed_id


STEWARD = User(id=ASKER, display_name="Sam Steward", email="sam@example.test", roles=["data_steward"])


def test_the_input_holds_only_the_feeds_mapped_elements_and_no_values_unless_asked(db_session, feed):
    from core.steps.rule_describe import build_input

    agent_input = build_input(db_session, feed_id=feed, user=STEWARD, request="volume is not negative",
                              settings=Settings(send_sample_values=False))
    assert [e.key for e in agent_input.elements] == ["instrument_id", "price_date", "volume"]
    assert all(e.values == [] for e in agent_input.elements)
    assert agent_input.references == [] and agent_input.asked_by == ASKER and agent_input.feed_id == feed


def test_sample_values_reach_the_input_only_when_send_sample_values_is_true(db_session, feed, monkeypatch):
    from core.steps import rule_describe

    monkeypatch.setattr(rule_describe, "_profile_samples", lambda session, feed_id: {"instr_id": ["syn-0001", "syn-0002"]})
    on = rule_describe.build_input(db_session, feed_id=feed, user=STEWARD, request="x",
                                   settings=Settings(send_sample_values=True))
    off = rule_describe.build_input(db_session, feed_id=feed, user=STEWARD, request="x",
                                    settings=Settings(send_sample_values=False))
    assert {e.key: e.values for e in on.elements}["instrument_id"] == ["syn-0001", "syn-0002"]
    assert all(e.values == [] for e in off.elements)


def test_only_a_data_steward_builds_a_rule_from_words(db_session, feed):
    from core.steps.rule_describe import build_input

    checker = User(id="dev-checker", display_name="Casey", email="c@example.test", roles=["checker"])
    with pytest.raises(NotAnApprover):
        build_input(db_session, feed_id=feed, user=checker, request="volume is not negative", settings=Settings())


def test_the_call_is_logged_and_makes_one_rule_spec_proposal_with_no_feed_column(db_session, feed, tmp_path):
    from core.steps.rule_describe import build_input, record_build

    agent_input = build_input(db_session, feed_id=feed, user=STEWARD, request="volume is not negative", settings=Settings())
    end_read(db_session)
    built = record_build(db_session, agent=agent_for(tmp_path), agent_input=agent_input)
    assert built.outcome == "rule_spec_built" and built.rule_key == "volume_not_negative" and built.notes == []
    assert built.spec.conditions[0].column == "volume"
    log = db_session.get(ProposalLogEntry, built.log_id)
    assert (log.agent_name, log.provider, log.prompt_id, log.prompt_version) == (
        "RuleBuilderAgent", "mock", "rule_builder", "v1")
    row = db_session.scalars(select(ProposalRow).where(ProposalRow.proposal_log_id == built.log_id)).one()
    assert (row.kind, row.feed_id, row.status, row.origin, row.required_approver_roles) == (
        "rule_spec", None, "pending", "agent", ["data_steward"])
    assert row.payload["feed_id"] == str(feed) and row.payload["asked_by"] == ASKER
    [stored] = list((tmp_path / "blob" / "agent-inputs" / "RuleBuilderAgent").glob("*.json"))
    assert ASKER not in stored.read_text(encoding="utf-8") and "volume is not negative" in stored.read_text(encoding="utf-8")


def test_a_fixed_answer_with_an_unknown_column_is_logged_and_noted(db_session, feed, tmp_path):
    from core.steps.rule_describe import build_input, record_build

    answer = {"spec": {"combine": "all", "conditions": [c(column="nope", op="not_null")]}, "rule_key": "nope_present",
              "description": "Nope is present.", "notes": []}
    agent_input = build_input(db_session, feed_id=feed, user=STEWARD, request="nope must be present", settings=Settings())
    end_read(db_session)
    built = record_build(db_session, agent=agent_for(tmp_path, FixedProvider(answer)), agent_input=agent_input)
    assert built.spec.conditions == [] and any('"nope"' in n for n in built.notes)
    assert db_session.get(ProposalLogEntry, built.log_id).provider == "fixed"
