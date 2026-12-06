"""Phase 7.32b, T1 (plan docs/plans/phase-7.32b.md, assumptions 1 to 6): a rule may declare references, each a read-only table
ref_<feed_code>_<element_key> (column `value`: the element's distinct values in that feed's latest released load). Code reads
the values from standard_records and loads them into the sandbox before it is locked; the rule is still one plain SELECT with
_row; a ref_ table it does not declare is refused; a feed with no released load is the typed reference_not_released."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy.exc import DBAPIError

from core.domain.load import Load
from core.domain.rules import RuleReference
from core.engine.references import ReferenceNotReleased, ReferenceTable, read_references
from core.engine.run import LoadPlan, MappedColumn, RuleToRun, execute_load
from core.engine.sandbox import RuleRefused, Sandbox, check_rule_sql, reference_sql
from core.repositories.configuration import RuleRepository
from core.repositories.tables import RuleRow
from ports.storage.local import LocalBlobStore
from tests.configured import a_registered_feed, approved_rule, certified_load, rule_proposal

REF = RuleReference(feed_code="syn_sec_master", element_key="isin")
TABLE = "ref_syn_sec_master_isin"
EXISTS = f'SELECT _row FROM curated WHERE "isin" IS NOT NULL AND "isin" NOT IN (SELECT value FROM "{TABLE}")'
CSV = "ISIN,QTY\nSYNA0001,1\nSYNZ9999,2\n,3\nSYNB0002,4\n"


def master(session, code: str = "syn_sec_master", isins=("SYNA0001", "SYNB0002", "SYNC0003")):
    feed = a_registered_feed(session, code)
    certified_load(session, feed, "released", values=[{"isin": v} for v in isins] + [{"isin": None}])
    return feed


def box_with(tmp_path: Path, refs: dict) -> Sandbox:
    box = Sandbox(timeout_seconds=5)
    file = tmp_path / "f.csv"
    file.write_text(CSV, encoding="utf-8")
    box.load_csv(file)
    box.execute('CREATE TABLE curated AS SELECT _row, "ISIN" AS isin FROM raw')
    for ref in refs.values():
        box.load_reference(ref)
    return box


def test_the_table_name_is_ref_feed_code_element_key():
    assert REF.table == TABLE


def test_values_are_read_by_code_from_the_latest_released_load(db_session, glossary):
    master(db_session)
    found = read_references(db_session, [REF])
    ref = found[TABLE]
    assert isinstance(ref, ReferenceTable)
    assert (ref.feed_code, ref.element_key, ref.data_type, ref.values) == (
        "syn_sec_master", "isin", "string", ["SYNA0001", "SYNB0002", "SYNC0003"])  # distinct, no empty value


def test_a_feed_with_no_released_load_is_reference_not_released(db_session, glossary):
    a_registered_feed(db_session, "syn_sec_master")
    unknown = RuleReference(feed_code="syn_no_such_feed", element_key="isin")
    found = read_references(db_session, [REF, unknown])
    for table, code in ((TABLE, "syn_sec_master"), ("ref_syn_no_such_feed_isin", "syn_no_such_feed")):
        assert isinstance(found[table], ReferenceNotReleased) and found[table].outcome == "reference_not_released"
        assert found[table].feed_code == code and found[table].message == f"reference not released: {code}"


def test_a_released_load_without_the_element_is_reference_not_released(db_session, glossary):
    feed = a_registered_feed(db_session, "syn_sec_master")
    certified_load(db_session, feed, "released", values=[{"cusip": "X"}])
    assert isinstance(read_references(db_session, [REF])[TABLE], ReferenceNotReleased)


def test_a_rule_reading_its_declared_reference_flags_the_rows_whose_value_is_missing_there(tmp_path):
    ref = ReferenceTable(table=TABLE, feed_code="syn_sec_master", element_key="isin", data_type="string",
                         values=["SYNA0001", "SYNB0002"])
    box = box_with(tmp_path, {TABLE: ref})
    try:
        box.lock()
        assert box.run_rule(EXISTS, references=[TABLE]) == [2]  # SYNZ9999; the empty value is not flagged
    finally:
        box.close()


def test_the_engine_runs_a_reference_rule_with_the_values_of_the_plan(tmp_path):
    blobs = LocalBlobStore(tmp_path / "blob")
    blobs.put("t/f.csv", CSV.encode())
    plan = LoadPlan(load=Load.model_construct(file_ref="t/f.csv", purpose="scheduled"), configuration_changed=False,
                    columns=[MappedColumn(source_field="ISIN", element_key="isin", data_type="string", mapping_id=uuid.uuid4())],
                    rules=[RuleToRun(rule_id=uuid.uuid4(), rule_key="isin_exists_in_syn_sec_master", sql=EXISTS,
                                     references=[REF])],
                    transformations=[], key_policy=None,
                    references={TABLE: ReferenceTable(table=TABLE, feed_code="syn_sec_master", element_key="isin",
                                                      data_type="string", values=["SYNA0001", "SYNB0002"])})
    outcome = execute_load(plan, blob_store=blobs, rule_timeout_seconds=5)
    assert outcome.failed is None
    assert [(r.row_number, r.flags) for r in outcome.records if r.flags] == [(2, ["isin_exists_in_syn_sec_master"])]
    statements = outcome.executed_sql
    assert reference_sql(TABLE, "string") in statements  # loaded by the engine's own statement ...
    assert statements.index(reference_sql(TABLE, "string")) < statements.index(EXISTS)  # ... before the rule
    assert not any("SYNA0001" in s for s in statements)  # the values are a bind parameter, never SQL text


def test_an_undeclared_ref_table_is_refused(tmp_path):
    ref = ReferenceTable(table=TABLE, feed_code="syn_sec_master", element_key="isin", data_type="string", values=["A"])
    with pytest.raises(RuleRefused, match=TABLE):
        check_rule_sql(EXISTS)  # an agent's rule declares none
    for sql in (EXISTS, f"SELECT _row FROM curated WHERE isin NOT IN (SELECT value FROM query_table('{TABLE}'))",
                EXISTS.replace(TABLE, TABLE.upper())):
        with pytest.raises(RuleRefused, match="does not declare"):
            check_rule_sql(sql, references=["ref_other_feed_isin"])
    check_rule_sql(EXISTS, references=[TABLE])
    box = box_with(tmp_path, {TABLE: ref})
    try:
        box.lock()
        with pytest.raises(RuleRefused, match="does not declare"):
            box.run_rule(EXISTS)  # the table is there, but this rule did not declare it
    finally:
        box.close()


def test_a_using_join_the_parser_cannot_bind_is_still_checked_for_ref_names():
    sql = f"SELECT a._row FROM curated a JOIN {TABLE} b USING (isin)"
    with pytest.raises(RuleRefused, match="does not declare"):
        check_rule_sql(sql)
    check_rule_sql(sql, references=[TABLE])
    check_rule_sql("SELECT a._row FROM curated a JOIN curated b USING (_row) WHERE a.isin IS NULL")


def test_the_sandbox_is_locked_when_the_rule_runs_and_takes_no_reference_after(tmp_path):
    ref = ReferenceTable(table=TABLE, feed_code="syn_sec_master", element_key="isin", data_type="string", values=["A"])
    box = box_with(tmp_path, {TABLE: ref})
    try:
        with pytest.raises(RuntimeError, match="not locked"):
            box.run_rule(EXISTS, references=[TABLE])
        box.lock()
        with pytest.raises(RuntimeError, match="locked"):
            box.load_reference(ref)
        with pytest.raises(Exception, match="(?i)external|disabled|permission"):  # file access is still off
            box.run_rule(f"SELECT _row FROM curated WHERE isin IN (SELECT * FROM read_csv('{tmp_path / 'f.csv'}'))",
                         references=[TABLE])
    finally:
        box.close()


def test_the_rules_row_stores_the_references_its_approved_proposal_holds(db_session, glossary):
    feed = a_registered_feed(db_session, "syn_trades_ref")
    rule = approved_rule(db_session, feed, "isin_exists_in_syn_sec_master", sql=EXISTS, description="Isin exists.",
                         references=[REF.model_dump()])
    assert rule.references == [REF]
    assert RuleRepository(db_session).current_for_feed(feed)[0].references == [REF]
    other = rule_proposal(db_session, feed, "isin_exists_two", sql=EXISTS, description="Isin exists.", decision="approved",
                          references=[REF.model_dump()])
    with pytest.raises(DBAPIError, match="references"):  # the trigger compares the new field too
        with db_session.begin_nested():
            db_session.add(RuleRow(feed_id=feed, version=1, proposal_id=other.id, rule_key="isin_exists_two", sql=EXISTS,
                                   description="Isin exists.", rule_references=[]))
            db_session.flush()
