"""Phase 7.30, T4: hold an unmapped column (docs/plans/phase-7.30.md). The third choice beside Ignore and Request: the
column is not loaded, blocks neither the mapping step nor go-live, the stewards are told once, and Ignore or Request is
still allowed later in the onboarding. No model call."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from core.repositories.configuration import MappingRepository
from core.repositories.errors import NotACannotMapColumn
from core.repositories.feeds import FeedRepository
from core.repositories.products import ProductRepository
from core.repositories.upload_sources import UploadSourceRepository
from core.steps.cannot_map import columns_not_loaded
from core.steps.completion import completion_report
from core.steps.feed_page import feed_page
from core.steps.onboarding import back, decide_cannot_map
from core.steps.product_page import product_page
from core.steps.s06_map import decide_mapping
from ports.connectors.catalogue import SourceCatalogue
from tests.test_api_onboarding import Real, upload_and_confirm
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_glossary_requests import at_mapping, pick
from tests.test_onboarding import IDENTITY, OPERATOR, approve, current, events, glossary_has_them, run_to, view, work

STEWARDS = ["dev-data-steward"]


class Recording:
    name = "recording"

    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def notify(self, *, recipient, subject, body, link=None):
        self.sent.append((recipient, body))
        return "id"


def hold(w, columns, notifier):
    decided = decide_cannot_map(w.session, session_id=w.session_id, action="hold", columns=columns, user=OPERATOR,
                                notifier=notifier, stewards=STEWARDS)
    w.session.commit()
    return decided


def states(w):
    return {c.column: c.state for c in view(w).cannot_map}




def settle_the_rest(w) -> None:
    glossary_has_them(w, [c.column for c in view(w).cannot_map if c.state == "undecided"])
    for item in [i for i in view(w).items if i.needs_decision]:
        decide_mapping(w.session, proposal_id=item.proposal_id, user=OPERATOR, decision="approved",
                       choice=item.payload.get("recommended") or item.payload["candidates"][0], note=None)
    w.session.commit()


def test_a_held_column_completes_the_mapping_step_is_not_loaded_and_tells_the_stewards_once(db_session, glossary, tmp_path):
    w, notifier = at_mapping(db_session, tmp_path), Recording()
    column = pick(w)[0]
    decided = hold(w, [column], notifier)
    assert decided.action == "hold" and decided.proposals == [] and states(w)[column] == "held"
    code = db_session.scalar(text("SELECT code FROM feeds WHERE id = :f"), {"f": w.feed_id})
    assert notifier.sent == [("dev-data-steward", f"{column} of {code} is on hold: not loaded, decision pending.")]
    assert [e.detail["columns"] for e in events(w, "column_held")] == [[column]]
    with pytest.raises(NotACannotMapColumn):  # held already
        hold(w, [column], notifier)
    db_session.rollback()

    settle_the_rest(w)
    approve(w)
    assert current(w).current_step == "glossary"
    assert column not in {m.source_field for m in MappingRepository(db_session).current_for_feed(w.feed_id)}

    back(db_session, session_id=w.session_id, to_step="mapping", user=OPERATOR)
    db_session.commit()
    work(w)
    assert states(w)[column] == "held" and len(notifier.sent) == 1


def test_go_live_goes_ahead_and_every_list_says_the_column_is_on_hold(db_session, glossary, tmp_path):
    w, notifier = at_mapping(db_session, tmp_path), Recording()
    column = pick(w)[0]
    hold(w, [column], notifier)
    settle_the_rest(w)
    approve(w)
    run_to(w, "go_live")
    report = completion_report(db_session, w.feed_id)
    assert report.ready_for_go_live and report.mappings.on_hold == [column] and report.mappings.undecided == 0
    assert f"{column}: on hold (not loaded, decision pending)." in report.words
    approve(w)  # the owner approves go-live
    work(w)  # the first load: released, the product exists
    lists = columns_not_loaded(db_session, w.feed_id)
    assert lists.on_hold == [column] and column not in lists.ignored + lists.waiting_for_glossary
    catalogue = SourceCatalogue.load(w.settings.source_catalogue, w.settings.allowed_source_hosts()).with_uploads(
        UploadSourceRepository(db_session).entries())
    page = feed_page(db_session, FeedRepository(db_session).get(w.feed_id), catalogue)
    assert page.not_loaded.on_hold == [column] and page.pending_holds == [column]
    shown = product_page(db_session, code=ProductRepository(db_session).for_feed(w.feed_id).code, user=OPERATOR,
                         identity=IDENTITY)
    assert shown.not_loaded.on_hold == [column]


@pytest.mark.parametrize("action, state", [("ignore", "ignored"), ("request", "requested")])
def test_ignore_and_request_still_work_on_a_held_column(db_session, glossary, tmp_path, action, state):
    w, notifier = at_mapping(db_session, tmp_path), Recording()
    column = pick(w)[0]
    hold(w, [column], notifier)
    decide_cannot_map(db_session, session_id=w.session_id, action=action, columns=[column], user=OPERATOR)
    db_session.commit()
    assert states(w)[column] == state and columns_not_loaded(db_session, w.feed_id).on_hold == []


@pytest.mark.anyio
async def test_the_route_accepts_hold_and_notifies_the_data_stewards(own_schema, tmp_path):  # noqa: F811
    async with Real(own_schema, tmp_path).app() as r:
        oid = (await upload_and_confirm(r.client))["onboarding_id"]
        r.worker.drain()  # the profile
        await r.call("POST", f"/{oid}/approve", json={})
        r.worker.drain()  # the mapping
        column = next(c["column"] for c in (await r.call("GET", f"/{oid}"))["cannot_map"] if c["state"] == "undecided")
        await r.call("POST", f"/{oid}/cannot-map", json={"action": "hold", "columns": [column]})
        stewards = sorted(u.id for u in IDENTITY.list_users() if "data_steward" in u.roles)
        told = committed(r.engine, "SELECT recipient FROM notifications WHERE subject LIKE 'Column on hold:%' ORDER BY recipient")
        assert [t[0] for t in told] == stewards  # one each
