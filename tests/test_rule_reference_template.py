"""Phase 7.32b, T2 (plan docs/plans/phase-7.32b.md, assumptions 7 to 10): the template exists_in_feed, offered in Rules -> Add
only for an element one of the feed's load dependencies (7.32a) also has in its released product; "Write the SQL myself" ticks
references from that same list; the back-test and the rule rows load the declared references; the agent sees nothing new.

The world is tests/test_onboarding.py's security master at its Rules step (B), and a referenced feed A whose released load
holds the values of one of B's mapped string elements, with a product holding that element."""

from __future__ import annotations

from dataclasses import replace
from functools import cache

import openpyxl
import pytest

from core.domain.manual import ManualRule
from core.engine.references import ReferenceNotReleased
from core.repositories.configuration import MappingRepository, RuleRepository
from core.repositories.errors import ManualItemRefused, ManualRuleRefused
from core.repositories.glossary import GlossaryRepository
from core.repositories.products import ProductRepository
from core.steps.dependencies import set_dependencies
from core.steps.onboarding import add_item, checked_rule_payload, manual_rule_input, workspace
from core.steps.rule_references import reference_options
from core.steps.rule_rows import RowsShown, draft_rows, rule_rows_plan
from core.steps.s09_rules import RuleStored, decide_rule, rules_input
from ports.identity.dev import DevIdentity
from tests.configured import a_registered_feed, certified_load
from tests.test_onboarding import DEMO, OPERATOR, make_world, run_to

TEAM = DevIdentity().get_user("dev-backend-team")
A = "syn_ref_master"


def string_column(w) -> tuple[str, str]:
    """(file column, element) of B's mapped string element with the most distinct values in the file (at least 3)."""
    glossary = GlossaryRepository(w.session)
    strings = [(m.source_field, m.element_key) for m in MappingRepository(w.session).current_for_feed(w.feed_id)
               if glossary.get_current(m.element_key).data_type == "string"]
    column, element = max(strings, key=lambda s: len(file_values(s[0])))
    assert len(file_values(column)) >= 3, strings
    return column, element


@cache
def _file_rows() -> list[tuple]:
    book = openpyxl.load_workbook(DEMO, read_only=True)
    try:
        return list(book.worksheets[0].iter_rows(values_only=True))
    finally:
        book.close()


def file_values(column: str) -> list[str]:
    rows = _file_rows()
    at = [str(h).lower() for h in rows[0]].index(column.lower())
    return sorted({str(r[at]) for r in rows[1:] if r[at] not in (None, "")})


def referenced_feed(w, element: str, values: list[str], *, product: bool = True):
    a = a_registered_feed(w.session, A)
    certified_load(w.session, a, "released", values=[{element: v} for v in values])
    if product:
        ProductRepository(w.session).create(code=A, name="Reference master", domain="security_master", feed_id=a,
                                            owner_id="dev-data-owner", visibility="open", element_keys=[element])
    return a


@pytest.fixture
def world(db_session, glossary, tmp_path):
    w = make_world(db_session, tmp_path)
    run_to(w, "rules")
    column, element = string_column(w)
    values = file_values(column)
    a = referenced_feed(w, element, values[1:])  # the first value is missing in A: its rows are flagged
    return w, a, column, element, values


def offers(w) -> list[dict]:
    return [o for o in workspace(w.session, session_id=w.session_id, settings=w.settings).inputs.rule_templates
            if o["template"] == "exists_in_feed"]


def add_rule(w, item):
    agent_input, proposed, own = manual_rule_input(w.session, session_id=w.session_id, item=item, ctx=w.ctx)
    payload = checked_rule_payload(agent_input, proposed, own, ctx=w.ctx)
    return add_item(w.session, session_id=w.session_id, item=item, user=OPERATOR, rule_payload=payload)


def test_the_template_is_offered_only_for_an_element_a_load_dependency_has_in_its_released_product(world):
    w, a, _, element, _ = world
    assert offers(w) == [] and reference_options(w.session, w.feed_id) == []  # no dependency yet
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    (offer,) = offers(w)
    ref = {"feed_code": A, "element_key": element}
    assert (offer["rule_key"], offer["element_keys"], offer["references"]) == (
        f"{element}_exists_in_{A}", [element], [ref])
    assert offer["description"].endswith(f"exists in {A}.")
    assert f'"ref_{A}_{element}"' in offer["sql"] and f'"{element}" IS NOT NULL' in offer["sql"]
    assert [r.model_dump() for r in reference_options(w.session, w.feed_id)] == [ref]
    shown = workspace(w.session, session_id=w.session_id, settings=w.settings).inputs.rule_references
    assert shown == [ref]


def test_no_offer_when_the_dependency_has_no_product_or_the_feed_does_not_map_the_element(db_session, glossary, tmp_path):
    w = make_world(db_session, tmp_path)
    run_to(w, "rules")
    column, element = string_column(w)
    a = referenced_feed(w, element, file_values(column), product=False)
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    assert offers(w) == []  # released, but no product
    mapped = {m.element_key for m in MappingRepository(w.session).current_for_feed(w.feed_id)}
    unmapped = next(e.key for e in GlossaryRepository(w.session).list_current() if e.key not in mapped)
    ProductRepository(w.session).create(code=A, name="Reference master", domain="security_master", feed_id=a,
                                        owner_id="dev-data-owner", visibility="open", element_keys=[unmapped])
    assert offers(w) == []  # its product holds an element the feed does not map


def test_the_agent_is_offered_nothing_new(world):
    w, a, _, _, _ = world
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    agent_input = rules_input(w.session, feed_id=w.feed_id, catalogue=_catalogue(w))
    offered = [o.template for e in agent_input.elements for o in e.templates] + [o.template for o in agent_input.feed_templates]
    assert "exists_in_feed" not in offered
    assert "reference" not in agent_input.model_dump_json()  # nothing about references reaches the model or the log


def _catalogue(w):
    from core.steps.onboarding import _catalogue

    return _catalogue(w.session, w.settings)


def test_the_template_back_tests_on_the_feed_file_and_is_stored_with_its_reference(world):
    w, a, column, element, values = world
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    (offer,) = offers(w)
    made = add_rule(w, ManualRule(kind="rule", template=offer["rule_key"]))
    assert made.payload["references"] == [{"feed_code": A, "element_key": element}]
    back = made.payload["backtest"]
    assert back["status"] == "ran" and 0 < back["flagged_rows"] < back["total_rows"]  # the rows of the missing value
    assert isinstance(decide_rule(w.session, proposal_id=made.id, user=OPERATOR, decision="approved"), RuleStored)
    stored = next(r for r in RuleRepository(w.session).current_for_feed(w.feed_id) if r.rule_key == offer["rule_key"])
    assert [r.model_dump() for r in stored.references] == made.payload["references"]


def test_a_manual_rule_with_a_ticked_reference_back_tests(world):
    w, a, _, element, _ = world
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    ref = {"feed_code": A, "element_key": element}
    sql = (f'SELECT c._row FROM curated c LEFT JOIN "ref_{A}_{element}" r ON r.value = c."{element}" '
           f'WHERE c."{element}" IS NOT NULL AND r.value IS NULL')
    item = ManualRule(kind="rule", rule_key="known_in_master", sql=sql, description="Known in the reference master.",
                      element_keys=[element], references=[ref])
    made = add_rule(w, item)
    assert made.payload["references"] == [ref] and made.payload["backtest"]["flagged_rows"] > 0
    undeclared = ManualRule(kind="rule", rule_key="reads_without_ticking", sql=sql, description="x", element_keys=[element])
    with pytest.raises(ManualRuleRefused, match="does not declare"):
        add_rule(w, undeclared)
    not_offered = ManualRule(kind="rule", rule_key="reads_other", sql=sql, description="x", element_keys=[element],
                             references=[{"feed_code": "syn_other_feed", "element_key": element}])
    with pytest.raises(ManualItemRefused, match="syn_other_feed"):
        add_rule(w, not_offered)


def test_the_rule_rows_of_a_pending_reference_rule_show_its_flagged_rows_and_value_counts(world):
    w, a, _, element, values = world
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    (offer,) = offers(w)
    made = add_rule(w, ManualRule(kind="rule", template=offer["rule_key"]))
    plan = rule_rows_plan(w.session, made.id)
    shown = draft_rows(plan, blob_store=w.ctx.blob_store, rule_timeout_seconds=5, failing_only=True, page=1, size=50)
    assert isinstance(shown, RowsShown) and shown.counts.failing > 0
    assert {r.values[element] for r in shown.rows} == {values[0]}  # only the value A does not hold
    assert shown.distribution.column == element and [v.value for v in shown.distribution.values] == [values[0]]
    assert [r.model_dump() for r in shown.rule.references] == [{"feed_code": A, "element_key": element}]


def test_the_rule_rows_say_reference_not_released_when_the_feed_has_no_released_load(world):
    w, a, _, _, _ = world
    set_dependencies(w.session, feed_id=w.feed_id, depends_on=[a], user=TEAM)
    (offer,) = offers(w)
    made = add_rule(w, ManualRule(kind="rule", template=offer["rule_key"]))
    plan = rule_rows_plan(w.session, made.id)
    gone = replace(plan, references={})  # as if A's release were not there when it was read
    shown = draft_rows(gone, blob_store=w.ctx.blob_store, rule_timeout_seconds=5, failing_only=True, page=1, size=50)
    assert isinstance(shown, ReferenceNotReleased) and shown.feed_code == A
