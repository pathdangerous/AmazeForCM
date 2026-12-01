"""Usage in the 7.15 reports and audit (phase 7.27, T3; plan docs/plans/phase-7.27.md, sections 6 and 10): query_runs feeds a `usage`
block of every report (counted by code, in UTC days and months) and one audit row per download. Views are counted; they are not rows
of the audit (a download is data leaving Amaze; a view is not). A query_spec proposal is decided like any other and shows as a decision."""

from __future__ import annotations

import json
import uuid
from datetime import date

import pytest
from sqlalchemy import text

from core.domain.report import Period
from core.repositories.proposals import ProposalRepository
from core.steps.audit import audit_csv, audit_rows
from core.steps.reports import build_numbers, figure_not_in_numbers
from tests.conftest import dev_user_for
from tests.test_api_consumer_query import make_world

RUN = ("INSERT INTO query_runs (created_at, user_id, product_id, product_code, load_id, kind, spec, spec_hash, rows_matched, "
       "rows_returned, ms) VALUES (CAST(:at AS timestamptz), :user, :product, :code, :load, :kind, CAST(:spec AS jsonb), :hash, "
       ":matched, :returned, 4)")
SPEC = json.dumps({"columns": ["volume"], "filters": [], "sort": []})


@pytest.fixture
def world(db_session, glossary, tmp_path):
    return make_world(db_session, tmp_path, "syn_loadable")


def add(session, world, at, kind, user, rows, code="syn_loadable"):
    product = session.execute(text("SELECT id FROM products WHERE code = 'syn_loadable'")).scalar_one()
    session.execute(text(RUN), {"at": at, "user": user, "product": product, "code": code, "load": uuid.uuid4(), "kind": kind,
                                "spec": SPEC, "hash": "c" * 64, "matched": rows, "returned": rows})


@pytest.fixture
def runs(db_session, world):
    add(db_session, world, "2026-11-10T23:59:59+00:00", "view", "dev-requester", 5)
    add(db_session, world, "2026-11-11T00:00:00+00:00", "csv", "dev-requester", 150)
    add(db_session, world, "2026-11-11T10:00:00+00:00", "xlsx", "dev-data-owner", 3)
    add(db_session, world, "2026-11-11T11:00:00+00:00", "view", "dev-data-owner", 2, code="not_this_owners_product")
    return world


def usage(session, day=None, month=None, who="dev-data-owner", role="data_owner"):
    period = Period.daily(day) if day else Period.monthly(*month)
    return build_numbers(session, subject_id=who, role=role, period=period).usage


def test_a_day_counts_the_runs_of_that_utc_day_only(db_session, runs):
    before = usage(db_session, day=date(2026, 11, 10))
    after = usage(db_session, day=date(2026, 11, 11))
    assert (before.queries, before.downloads, before.users, before.rows_delivered) == (1, 0, 1, 5)  # 23:59:59 UTC
    assert (after.queries, after.downloads, after.users, after.rows_delivered) == (0, 2, 2, 153)  # 00:00:00 UTC onward


def test_a_month_adds_its_days_and_names_each_product(db_session, runs):
    month = usage(db_session, month=(2026, 11))
    assert (month.queries, month.downloads, month.users, month.rows_delivered) == (1, 2, 2, 158)
    assert [(p.product_code, p.queries, p.downloads, p.users, p.rows_delivered) for p in month.by_product] == [
        ("syn_loadable", 1, 2, 2, 158)]


def test_a_run_of_a_product_the_owner_does_not_own_is_not_counted_but_the_stewards_report_counts_every_feed(db_session, runs):
    assert usage(db_session, month=(2026, 11)).rows_delivered == 158
    assert usage(db_session, month=(2026, 11), who="dev-data-steward", role="data_steward").rows_delivered == 158
    assert usage(db_session, month=(2026, 10)).queries == 0 and usage(db_session, month=(2026, 10)).by_product == []


def test_the_usage_figures_are_figures_a_narrative_may_state(db_session, runs):
    numbers = build_numbers(db_session, subject_id="dev-data-owner", role="data_owner", period=Period.monthly(2026, 11))
    data = numbers.model_dump(mode="json")
    assert figure_not_in_numbers("158 rows were delivered to 2 people.", data) is None
    assert figure_not_in_numbers("999 rows were delivered.", data) is not None


def test_a_report_with_no_runs_has_a_usage_block_of_zeros(db_session, world):
    assert usage(db_session, month=(2026, 11)).model_dump() == {"queries": 0, "downloads": 0, "users": 0, "rows_delivered": 0,
                                                                  "by_product": []}


# ---------------------------------------------------------------- the audit

def test_each_download_is_an_audit_row_and_a_view_is_not(db_session, runs):
    rows = [r for r in audit_rows(db_session, month="2026-11") if r.kind == "query"]
    assert [(r.who, r.decision, r.item, r.feed_code, r.by) for r in rows] == [
        ("dev-requester", "downloaded", "query", "syn_loadable", "manual"),
        ("dev-data-owner", "downloaded", "query", "syn_loadable", "manual")]
    assert "150 rows" in rows[0].summary and "csv" in rows[0].summary and "cccccccc" in rows[0].summary
    assert [r.who for r in audit_rows(db_session, month="2026-11", person="dev-requester") if r.kind == "query"] == ["dev-requester"]
    assert audit_rows(db_session, month="2026-10") == []


def test_the_audit_csv_has_the_download_rows_too(db_session, runs):
    body = audit_csv(audit_rows(db_session, month="2026-11"))
    assert body.count("downloaded") == 2 and "query" in body


def test_a_query_proposal_the_requester_decided_is_a_decision_row_with_no_feed(db_session, logged_call):
    repo = ProposalRepository(db_session)
    proposal = repo.create(proposal_log_id=logged_call.id, kind="query_spec", autonomy="A2", required_approver_roles=["requester"],
                           payload={"product_code": "syn_loadable", "asked_by": "dev-requester", "request": "r", "notes": [],
                                    "spec": {"columns": ["volume"], "filters": [], "sort": []}})
    repo.record_decision(proposal.id, user=dev_user_for("requester"), decision="approved", note="edited")
    day = db_session.execute(text("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM')")).scalar_one()
    [row] = [r for r in audit_rows(db_session, month=day) if r.item == "query_spec"]
    assert (row.kind, row.who, row.role, row.decision, row.by, row.feed_id, row.note) == (
        "decision", "dev-requester", "requester", "approved", "agent", None, "edited")
