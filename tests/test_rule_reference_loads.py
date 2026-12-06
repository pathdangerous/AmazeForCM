"""Phase 7.32b, T3 (plan docs/plans/phase-7.32b.md, assumption 11): a scheduled load runs a reference rule with the values read
when the load starts (plan_load). Released: the rows whose value the referenced feed lacks are flagged and the load is certified
as usual. Not released: a rule error (7.33b) "reference not released: <feed code>", the other rules run, the load is held. A
go-live test load fails on it, as on any rule error."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from core.engine.references import ReferenceTable
from core.engine.run import execute_load, plan_load, record_load
from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.steps.pipeline import pipeline_plan
from core.steps.s15_certify import HeldConsumersWarned, Released
from core.steps.s20_create_product import FinishContext
from ports.notify.inapp import InAppNotifier
from ports.storage.local import LocalBlobStore
from tests.configured import a_registered_feed, approved_mapping, approved_rule, certified_load, go_live, volume_csv
from tests.step_chains import run_scheduled

A = "syn_ref_ids"
REF = {"feed_code": A, "element_key": "instrument_id"}
TABLE = f"ref_{A}_instrument_id"
KNOWN = (f"instrument_id_exists_in_{A}",
         f'SELECT _row FROM curated WHERE "instrument_id" IS NOT NULL AND "instrument_id" NOT IN (SELECT value FROM "{TABLE}")')
VOLUME = ("volume_over_100000", "SELECT _row FROM curated WHERE volume > 100000")


def trades(session, code: str = "syn_ref_trades"):
    """B: a registered feed of volume_csv() with the volume rule and the reference rule, and a go-live pinning them."""
    from tests.onboarded import registered_feed

    feed = FeedRepository(session).create_candidate(code=code, name="Trades", source_code=code, connector="local_file",
                                                    source_ref=f"files/{code}.csv")
    registered_feed(session, feed.id, owner_id="dev-data-owner", visibility="open")
    for field, key in (("instr_id", "instrument_id"), ("trade_date", "price_date"), ("traded_qty", "volume")):
        approved_mapping(session, feed.id, field, key)
    approved_rule(session, feed.id, VOLUME[0], sql=VOLUME[1], description="Volume is at most 100000.")
    approved_rule(session, feed.id, KNOWN[0], sql=KNOWN[1], description=f"Instrument id exists in {A}.", references=[REF])
    return feed.id, go_live(session, feed.id)


def master(session, released: bool = True):
    """A: its released load knows syn-0001 to syn-0018 (volume_csv(20) has syn-0001 to syn-0020)."""
    feed = a_registered_feed(session, A)
    if released:
        certified_load(session, feed, "released", values=[{"instrument_id": f"syn-{n:04d}"} for n in range(1, 19)])
    return feed


@pytest.fixture
def world(db_session, glossary, tmp_path):
    context = FinishContext(notifier=InAppNotifier(db_session), threshold=Decimal("90"), operations=["dev-operations"],
                            backend_team=["dev-backend-team"])
    return SimpleNamespace(session=db_session, blobs=LocalBlobStore(tmp_path / "blob"), context=context)


def deliver(world, feed, live, content: str):
    key = f"raw/{feed}/f.csv"
    world.blobs.put(key, content.encode())
    return run_scheduled(world.session, world.blobs, feed, live.id, file_ref=key, context=world.context)


def test_a_released_reference_flags_the_rows_it_lacks_and_the_load_is_certified_as_usual(world):
    master(world.session)
    feed, live = trades(world.session)
    finished = deliver(world, feed, live, volume_csv(20, 1))  # row 1: volume; rows 19, 20: not in A -> 17 of 20 unflagged
    assert finished.run.stages[2].detail["rules"] == {VOLUME[0]: 1, KNOWN[0]: 2}
    assert "rule_errors" not in finished.run.stages[2].detail
    assert isinstance(finished.certification, HeldConsumersWarned)  # 85.0, below 90: held for its score, as usual
    assert finished.certification.reason != "rule_error" and finished.certification.trust_score == Decimal("85.0")
    again = deliver(world, feed, live, volume_csv(20, 0).replace("syn-0019", "syn-0001").replace("syn-0020", "syn-0002"))
    assert isinstance(again.certification, Released) and again.run.load.status == "released"  # every id known: 100.0


def test_the_values_are_the_ones_read_when_the_load_starts(world):
    master(world.session)
    feed, live = trades(world.session)
    blobs, session = world.blobs, world.session
    blobs.put("raw/x.csv", volume_csv(4, 0).encode())
    load = LoadRepository(session).create(feed_id=feed, file_ref="raw/x.csv", purpose="scheduled", go_live_id=live.id)
    LoadRepository(session).record_arrival(load.id, outcome="on_time_complete", detail={}, content_sha256="ab" * 32)
    plan = plan_load(session, load.id)
    ref = plan.references[TABLE]
    assert isinstance(ref, ReferenceTable) and ref.values == [f"syn-{n:04d}" for n in range(1, 19)]


def test_a_reference_not_released_is_a_rule_error_and_the_load_is_held(world):
    master(world.session, released=False)
    feed, live = trades(world.session)
    finished = deliver(world, feed, live, volume_csv(10, 1))
    assert finished.run.load.status == "held"
    assert isinstance(finished.certification, HeldConsumersWarned) and finished.certification.reason == "rule_error"
    errors = world.session.execute(text("SELECT rule_key, error FROM rule_errors WHERE load_id = :l"),
                                   {"l": finished.run.load.id}).all()
    assert [(e.rule_key, e.error) for e in errors] == [(KNOWN[0], f"reference not released: {A}")]
    assert finished.run.stages[2].detail["rules"] == {VOLUME[0]: 1}  # the other rule ran


def test_the_go_live_test_load_fails_on_a_reference_not_released(world):
    master(world.session, released=False)
    feed, _ = trades(world.session)
    world.blobs.put("raw/test.csv", volume_csv(4, 0).encode())
    load = LoadRepository(world.session).create(feed_id=feed, file_ref="raw/test.csv", purpose="go_live_test")
    plan = plan_load(world.session, load.id)
    outcome = execute_load(plan, blob_store=world.blobs, rule_timeout_seconds=5)
    assert outcome.failed is not None and outcome.failed.reason == "rule_failed"
    assert outcome.failed.detail["message"] == f"Rule {KNOWN[0]} failed: reference not released: {A}"
    assert record_load(world.session, plan, outcome).load.status == "failed_rolled_back"


def test_the_pipeline_dry_run_reads_the_references_too(world):
    master(world.session)
    feed, _ = trades(world.session)
    assert isinstance(pipeline_plan(world.session, feed).references[TABLE], ReferenceTable)
