"""Review fixes 1 and 2, on real sessions in their own schema (the API's real session factory).

1. Every step that changes a requirement locks its row first: two concurrent picks give one success and
   one 409, never a 500.
2. No database connection is held during a model call: the API builds the agent's input, ends the read
   transaction, calls the model, then locks the requirement, checks its status again and writes. A
   status change during the call gives 409 and writes nothing.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid

import pytest

from ports.llm.mock import MockProvider
from tests.schedules import SCHEDULE
from tests.test_commit_visibility import (  # noqa: F401 (flow and own_schema are fixtures)
    BLAKE,
    GLENN,
    RILEY,
    SAM,
    CASEY,
    OPAL,
    amaze_post,
    bond_feed,
    call,
    committed,
    flow,
    glossary_worker,
    go_live,
    own_schema,
    p6,
    queued_run,
)

pytestmark = pytest.mark.anyio


class WatchingProvider:
    """The mock provider, checking the pool on every call; optionally doing something during the call."""

    name = "mock"

    def __init__(self, engine, during_call=None):
        self.engine, self.during_call, self.checked_out = engine, during_call, []

    def complete(self, **kwargs):
        self.checked_out.append(self.engine.pool.checkedout())
        if self.during_call is not None:
            self.during_call()
        return MockProvider().complete(**kwargs)


def use_provider(provider):
    from apps.api.deps import get_llm_provider_port
    from apps.api.main import app

    app.dependency_overrides[get_llm_provider_port] = lambda: provider


# ---------------------------------------------------------------- fix 1


async def test_two_concurrent_picks_give_one_success_and_one_409(own_schema, flow, monkeypatch):
    """Both requests wait at a barrier just after the requirement's status is read. With the row locked
    first, the second waits for the first to commit and then finds the source already selected (409)."""
    import core.steps.s3_pick as s3_pick
    from core.repositories.proposals import ProposalRepository

    barrier = threading.Barrier(2)

    class WaitingProposals(ProposalRepository):
        def get(self, proposal_id):
            try:
                barrier.wait(timeout=1.5)
            except threading.BrokenBarrierError:
                pass  # the other request is waiting for the row lock: go on alone
            return super().get(proposal_id)

    async with flow() as f:
        listed = await f.listed()
        monkeypatch.setattr(s3_pick, "ProposalRepository", WaitingProposals)
        bodies = [{"proposal_id": c["proposal_id"], "accepted_conditions": c["source"]["conditions"]}
                  for c in listed.values()]
        responses = await asyncio.gather(*(
            f.client.post(f"/api/consumer/requirements/{f.id}/pick", headers=RILEY, json=body) for body in bodies),
            return_exceptions=True)
    assert not [r for r in responses if isinstance(r, BaseException)], responses
    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    assert committed(own_schema, "SELECT count(*) FROM source_choices WHERE requirement_id = :id", id=f.id) == [(1,)]


async def test_two_requirements_selecting_the_same_new_source_at_once_make_one_feed(own_schema, flow, monkeypatch):
    """Review fix 1 (second round): feed_for takes an advisory lock on the source code before it looks
    for the feed. Both requests wait at a barrier just after that look; without the lock both find no
    feed and both create one, and the second fails on the unique index (a 500)."""
    import core.steps.known_source as known_source
    from core.repositories.feeds import FeedRepository

    barrier = threading.Barrier(2)

    class WaitingFeeds(FeedRepository):
        def get_by_source(self, source_code):
            found = super().get_by_source(source_code)
            try:
                barrier.wait(timeout=1.5)
            except threading.BrokenBarrierError:
                pass  # the other request waits for the advisory lock: go on alone
            return found

    async with flow() as f:
        first = await f.raised("volume", ("volume",))
        second = await f.raised("volume", ("volume",))
        monkeypatch.setattr(known_source, "FeedRepository", WaitingFeeds)
        # return_exceptions: wait for both, so a failing request cannot leave the other's session open
        responses = await asyncio.gather(*(
            f.client.post(f"/api/consumer/requirements/{rid}/find-source", headers=RILEY) for rid in (first, second)),
            return_exceptions=True)
    assert not [r for r in responses if isinstance(r, BaseException)], responses
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert committed(own_schema, "SELECT count(*) FROM feeds WHERE source_code = 'syn_exchange_volumes'") == [(1,)]
    assert committed(own_schema, "SELECT count(*) FROM source_choices") == [(2,)]


# ---------------------------------------------------------------- review fix 3: the source fetch


def _selected_volume(engine):
    """A requirement selected to the known source syn_exchange_volumes, committed; returns its feed id."""
    from core.repositories.requirements import RequirementRepository
    from core.seed import seed_glossary  # noqa: F401 (own_schema seeded the glossary)
    from core.steps.known_source import find_known_source
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.db import get_sessionmaker

    with get_sessionmaker(engine)() as session:
        requirement = RequirementRepository(session).create(requester_id="dev-requester", title="volume",
                                                            element_keys=["volume"])
        feed_id = find_known_source(session, requirement_id=requirement.id,
                                    catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE)).feed.id
        session.commit()
    return feed_id


def _connector(on_fetch):
    from ports.config import REPO_ROOT
    from ports.connectors.local_file import LocalFileConnector

    class Spy(LocalFileConnector):
        def fetch(self, source_ref):
            on_fetch()
            return super().fetch(source_ref)

    return lambda name: Spy(REPO_ROOT / "fixtures" / "sources")


def _daily(engine, tmp_path, factory):
    from apps.api.jobs import DailyFetch
    from ports.db import get_sessionmaker
    from ports.storage.local import LocalBlobStore

    return DailyFetch(session_factory=get_sessionmaker(engine), blob_store=LocalBlobStore(tmp_path / "blob"),
                      # the whole backend team, as the API path tells it (dev-operator joined it in phase 7.8)
                      connector_factory=factory, backend_team=lambda: ["dev-backend-team", "dev-operator"])


def test_no_connection_is_held_during_the_connector_call(own_schema, tmp_path):
    _selected_volume(own_schema)
    seen = []
    assert _daily(own_schema, tmp_path, _connector(lambda: seen.append(own_schema.pool.checkedout()))).run() == {
        "syn_exchange_volumes": "fetched"}
    assert seen == [0]


async def test_no_connection_is_held_during_the_first_fetch(own_schema, flow):
    from apps.api.deps import get_connector_factory
    from apps.api.main import app

    seen = []
    async with flow() as f:
        app.dependency_overrides[get_connector_factory] = lambda: _connector(
            lambda: seen.append(own_schema.pool.checkedout()))
        await f.raised("volume", ("volume",))
        found = await f.step("find-source")
    assert found["fetch"]["outcome"] == "fetched" and seen == [0]


async def test_a_release_and_a_fetch_of_the_same_feed_at_once_both_succeed(own_schema, flow, tmp_path, monkeypatch):
    """Independent review, fix 1. The fetch locks the feed row, then each requirement that selects it. A
    release locks the requirement, then inserts a source_choices row whose foreign key takes a key-share
    lock on the feed. With FOR UPDATE on the feed each waits for the other and PostgreSQL aborts one (a
    500 on the release, or a lost fetch). FOR NO KEY UPDATE does not conflict with a key-share lock.

    The fetch holds the feed lock until the release has been sent and has had time to reach its insert."""
    import core.steps.s4_fetch as s4_fetch
    from core.repositories.source_fetches import SourceFetchRepository

    feed_locked, release_sent = threading.Event(), threading.Event()

    class WaitingFetches(SourceFetchRepository):
        def record(self, **kwargs):
            row = super().record(**kwargs)
            pid = self._session.connection().exec_driver_sql("SELECT pg_backend_pid()").scalar()
            feed_locked.set()  # record_fetch holds the feed row lock now
            release_sent.wait(timeout=5)
            # the release has reached its insert when it has committed its row, or when it waits on this backend's lock
            # (the old deadlock shape); no fixed sleep
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if committed(own_schema, "SELECT 1 FROM source_choices WHERE action = 'released'") \
                        or _wait_for_lock_on(own_schema, pid, timeout=0.05):
                    break
            return row

    _selected_volume(own_schema)
    [(requirement_id,)] = committed(own_schema, "SELECT id FROM requirements")
    monkeypatch.setattr(s4_fetch, "SourceFetchRepository", WaitingFetches)
    results = {}
    job = threading.Thread(target=lambda: results.update(_daily(own_schema, tmp_path, _connector(lambda: None)).run()))
    async with flow() as f:
        job.start()
        assert await asyncio.to_thread(feed_locked.wait, 5)
        release_sent.set()
        try:
            response = await f.client.post(f"/api/consumer/requirements/{requirement_id}/release", headers=RILEY)
        except Exception as exc:  # noqa: BLE001 (a deadlock reaches the test as an exception; reported below)
            response = exc
        finally:
            await asyncio.to_thread(job.join, 30)  # never leave the job's session open: the schema is dropped
    assert not isinstance(response, Exception), repr(response)
    assert response.status_code == 200, response.text
    assert results == {"syn_exchange_volumes": "fetched"}
    assert committed(own_schema, "SELECT status FROM requirements") == [("no_source_found",)]
    assert committed(own_schema, "SELECT action FROM source_choices ORDER BY version") == [("selected",), ("released",)]


def test_the_first_fetch_and_the_daily_job_at_once_send_one_notification(own_schema, tmp_path):
    """Both fetch at once (a barrier inside the connector). The notification is decided after the fetch,
    with the feed row locked, so only the first to write sees a feed with no file yet."""
    from apps.api.routers.consumer import _first_fetch
    from ports.config import Settings
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.db import get_sessionmaker
    from ports.identity.dev import DevIdentity
    from ports.notify.inapp import InAppNotifier
    from ports.storage.local import LocalBlobStore

    feed_id = _selected_volume(own_schema)
    barrier = threading.Barrier(2)
    factory = _connector(lambda: barrier.wait(timeout=10))
    errors = []

    def first_fetch():  # what POST .../find-source runs after committing the selection
        try:
            with get_sessionmaker(own_schema)() as session:
                _first_fetch(session, feed_id, identity=DevIdentity(), catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE),
                             notifier=InAppNotifier(session), blob_store=LocalBlobStore(tmp_path / "api-blob"),
                             connector_factory=factory, settings=Settings(_env_file=None))
        except Exception as exc:  # noqa: BLE001 (reported below)
            errors.append(exc)

    api = threading.Thread(target=first_fetch)
    api.start()
    job_result = _daily(own_schema, tmp_path, factory).run()
    api.join(timeout=30)
    assert errors == [] and job_result == {"syn_exchange_volumes": "fetched"}
    assert committed(own_schema, "SELECT count(*) FROM source_fetches") == [(2,)]
    # one notification per member of the backend team (since phase 7.8 dev-operator is one too), never two
    assert committed(own_schema, "SELECT recipient, count(*) FROM notifications WHERE subject LIKE 'File ready%' "
                                 "GROUP BY recipient ORDER BY recipient") == [("dev-backend-team", 1), ("dev-operator", 1)]


# ---------------------------------------------------------------- fix 2


async def test_no_connection_is_held_during_any_model_call(own_schema, flow):
    provider = WatchingProvider(own_schema)
    async with flow() as f:
        use_provider(provider)
        await f.listed()  # find-source (S1), scope decision, sources (S2)
        await f.raised("yield to maturity", ("yield_to_maturity",))
        await f.step("find-source")
        await f.step("scope/decision", {"decision": "rejected"})
        await f.step("scope", {"note": "internal desk data"})  # S1 again
        await f.post("/api/consumer/search/assist", {"q": "closing prices"})
        await f.raised("volume", ("volume",))  # phase 4: the ProfilerAgent's call
        await f.step("find-source")
        await f.amaze("syn_exchange_volumes", "profile")
        await f.amaze("syn_exchange_volumes", "profile/summary")
        await f.amaze("syn_exchange_volumes", "signoff", {"outcome": "meets"})  # phase 5: the MappingAgent's call
        await f.amaze("syn_exchange_volumes", "register", {"owner_id": "dev-data-owner", "visibility": "open"})
        proposed = await f.client.post(f"/api/amaze/feeds/{f.feed_id}/mappings/propose", headers=SAM, json={})
        assert proposed.status_code == 200, proposed.text
        # phase 6: the steward maps the columns, then the RuleRecommenderAgent's and the ReviewSummariserAgent's calls
        for item in proposed.json()["result"]["recommended"]:
            await amaze_post(f.client, f"proposals/{item['proposal_id']}/decision", {"decision": "approved"})
        await amaze_post(f.client, f"feeds/{f.feed_id}/rules/propose", {})
        await amaze_post(f.client, f"feeds/{f.feed_id}/go-live/summary", {}, headers=BLAKE)
    # IntentAgent x3, SourceDiscoveryAgent, DiscoveryAssistant, ProfilerAgent, MappingAgent, RuleRecommenderAgent,
    # ReviewSummariserAgent
    assert provider.checked_out == [0, 0, 0, 0, 0, 0, 0, 0, 0]


async def test_no_connection_is_held_during_the_transformation_agents_call(own_schema, flow):
    """Phase 7.8, task 4.3: read, end the transaction, call, lock, write."""
    from tests.test_commit_visibility import messy_feed

    feed_id = messy_feed(own_schema)
    provider = WatchingProvider(own_schema)
    async with flow() as f:
        use_provider(provider)
        await amaze_post(f.client, f"feeds/{feed_id}/transformations/propose", {})
    assert provider.checked_out == [0]


async def test_a_proposal_made_during_the_transformation_call_gives_409_and_a_discard_row(own_schema, flow):
    from ports.db import get_sessionmaker
    from tests.configured import transformation_proposal
    from tests.test_commit_visibility import messy_feed

    feed_id = messy_feed(own_schema)

    def someone_else_proposes():  # on its own session, while the model answers
        with get_sessionmaker(own_schema)() as session:
            transformation_proposal(session, uuid.UUID(feed_id), "instr_id", [{"op": "trim"}])
            session.commit()

    async with flow() as f:
        use_provider(WatchingProvider(own_schema, during_call=someone_else_proposes))
        response = await f.client.post(f"/api/amaze/feeds/{feed_id}/transformations/propose", headers=SAM, json={})
    assert response.status_code == 409, response.text
    [(reason,)] = committed(own_schema, "SELECT reason FROM proposal_log_discards")
    assert reason.startswith("TransformationAlreadyProposed")
    assert committed(own_schema, "SELECT count(*) FROM proposals WHERE kind = 'transformation'") == [(1,)]  # theirs


async def test_no_connection_is_held_while_code_counts_the_proposed_keys_duplicates(own_schema, flow, monkeypatch):
    """Phase 7.8, task 3.2: the ProfilerAgent's after_answer reads the file (BlobStore.get) and counts duplicates
    with DuckDB after the call row is committed and before any write, holding no connection."""
    import core.steps.s02_profile as step_02
    from ports.storage.local import LocalBlobStore as Blobs

    seen = {"get": [], "duplicate_key_found": []}
    real_get, real_count = Blobs.get, step_02.duplicate_key_found

    def watched_get(self, ref):
        seen["get"].append(own_schema.pool.checkedout())
        return real_get(self, ref)

    def watched_count(path, columns):
        seen["duplicate_key_found"].append(own_schema.pool.checkedout())
        return real_count(path, columns)

    provider = WatchingProvider(own_schema)
    async with flow() as f:
        use_provider(provider)
        await f.raised("volume", ("volume",))
        await f.step("find-source")
        await f.amaze("syn_exchange_volumes", "profile")
        monkeypatch.setattr(Blobs, "get", watched_get)
        monkeypatch.setattr(step_02, "duplicate_key_found", watched_count)
        await f.amaze("syn_exchange_volumes", "profile/summary")
    assert seen["get"] and seen["duplicate_key_found"]
    assert set(seen["get"]) == {0} and set(seen["duplicate_key_found"]) == {0}


async def test_a_new_profile_during_the_summary_gives_409_and_a_discard_row(own_schema, flow):
    """Phase 4 plan, assumption 16: the summary's before_write locks the feed and finds a newer profile."""
    from ports.db import get_sessionmaker
    from tests.onboarded import profiled

    async with flow() as f:
        await f.raised("volume", ("volume",))
        await f.step("find-source")
        await f.amaze("syn_exchange_volumes", "profile")

        def newer_profile():  # another person profiles the feed while the model answers, on its own session
            with get_sessionmaker(own_schema)() as session:
                profiled(session, f.feed_id)
                session.commit()

        use_provider(WatchingProvider(own_schema, during_call=newer_profile))
        response = await f.client.post(f"/api/amaze/feeds/{f.feed_id}/profile/summary",
                                       headers={"X-Dev-User": "dev-backend-team"}, json={})
    assert response.status_code == 409, response.text
    [(reason,)] = committed(own_schema, "SELECT reason FROM proposal_log_discards")
    assert reason.startswith("ProfileSuperseded")
    assert committed(own_schema, "SELECT count(*) FROM proposals WHERE kind = 'profile_summary'") == [(0,)]


@pytest.mark.parametrize("action", ["find-source", "sources"])
async def test_a_status_change_during_the_model_call_gives_409_and_logs_it_as_discarded(own_schema, flow, action):
    from sqlalchemy import text

    async with flow() as f:
        await f.raised()
        if action == "sources":
            await f.step("find-source")
            await f.step("scope/decision", {"decision": "approved"})
        before = committed(own_schema, "SELECT count(*) FROM proposal_log")

        def change_status():  # another request moves the requirement on, on its own connection
            with own_schema.begin() as connection:
                connection.execute(text("UPDATE requirements SET status = 'rejected' WHERE id = :id"), {"id": f.id})

        use_provider(WatchingProvider(own_schema, during_call=change_status))
        response = await f.client.post(f"/api/consumer/requirements/{f.id}/{action}", headers=RILEY, json={})
    assert response.status_code == 409, response.text
    # Exactly one committed call row, and one discard row pointing at it; no proposal, no status change.
    assert committed(own_schema, "SELECT count(*) FROM proposal_log") == [(before[0][0] + 1,)]
    [(reason, proposals)] = committed(
        own_schema, "SELECT d.reason, (SELECT count(*) FROM proposals p WHERE p.proposal_log_id = d.proposal_log_id) "
                    "FROM proposal_log_discards d")
    assert reason.startswith("RequirementNotInStatus") and proposals == 0
    assert committed(own_schema, "SELECT status FROM requirements WHERE id = :id", id=f.id) == [("rejected",)]


async def test_the_call_row_is_committed_before_the_request_writes(own_schema, flow, monkeypatch):
    """Review round 3, fix 2: when the step takes its lock (before_write), the call row is already
    committed, so no later failure of the request can lose it."""
    import core.steps.s1_scope as s1_scope

    seen = []
    original = s1_scope.locked_in

    def watching(session, requirement_id, allowed, what):
        seen.append(committed(own_schema, "SELECT count(*) FROM proposal_log")[0][0])
        return original(session, requirement_id, allowed, what)

    async with flow() as f:
        await f.raised()
        monkeypatch.setattr(s1_scope, "locked_in", watching)
        await f.step("find-source")
    assert seen == [1]


async def test_a_notifier_failure_after_the_call_leaves_its_call_row(own_schema, flow):
    """The agent lists no source, then telling the backend team fails: the request fails and is rolled
    back, but the call row was committed when the call ended. No discard row: the answer was used (it
    listed none); the request failed afterwards."""
    from apps.api.deps import get_request_notifier
    from apps.api.main import app

    class ListsNone(WatchingProvider):
        def complete(self, **kwargs):
            if kwargs["prompt_id"] == "source_discovery":
                from core.domain.sourcing import SourceDiscoveryOutput
                from ports.llm.base import LLMResult

                return LLMResult(output=SourceDiscoveryOutput(ranked=[]), provider="mock", model="mock",
                                 model_version="1", prompt_id="source_discovery", prompt_version="v1", latency_ms=0,
                                 raw_ref=None)
            return super().complete(**kwargs)

    class FailingNotifier:
        name = "failing"

        def notify(self, **kwargs):
            raise RuntimeError("notifier down")

    async with flow() as f:
        use_provider(ListsNone(own_schema))
        await f.raised()
        await f.step("find-source")
        await f.step("scope/decision", {"decision": "approved"})
        app.dependency_overrides[get_request_notifier] = lambda: FailingNotifier()
        with pytest.raises(RuntimeError, match="notifier down"):
            await f.client.post(f"/api/consumer/requirements/{f.id}/sources", headers=RILEY, json={})
    assert committed(own_schema, "SELECT agent_name FROM proposal_log ORDER BY created_at") == [
        ("IntentAgent",), ("SourceDiscoveryAgent",)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log_discards") == [(0,)]
    assert committed(own_schema, "SELECT status FROM requirements WHERE id = :id", id=f.id) == [("scope_confirmed",)]


# ---------------------------------------------------------------- phase 4: steps 02 to 04 on real sessions


def _lifecycle_with_a_file(engine, blobs):
    """A candidate feed of syn_instrument_lifecycle with one fetched file, committed; returns its id."""
    import uuid

    from core.repositories.feeds import FeedRepository
    from core.repositories.source_fetches import SourceFetchRepository
    from ports.config import REPO_ROOT
    from ports.db import get_sessionmaker

    with get_sessionmaker(engine)() as session:
        feed = FeedRepository(session).create_candidate(
            code="syn_instrument_lifecycle", name="Instrument lifecycle", source_code="syn_instrument_lifecycle",
            connector="local_file", source_ref="files/instrument_lifecycle.csv")
        key = f"raw/{feed.code}/2026-11-15/{uuid.uuid4()}/instrument_lifecycle.csv"
        content = (REPO_ROOT / "fixtures" / "sources" / "files" / "instrument_lifecycle.csv").read_bytes()
        blobs.put(key, content)
        SourceFetchRepository(session).record(feed_id=feed.id, outcome="fetched", blob_ref=key, size_bytes=len(content))
        session.commit()
        return feed.id


class _WatchedBlobs:
    """The local blob store, recording the pool on every get() and optionally waiting at a barrier."""

    def __init__(self, inner, engine, barrier=None):
        self.inner, self.engine, self.barrier, self.checked_out = inner, engine, barrier, []
        self.name = "watched"

    def put(self, key, data):
        return self.inner.put(key, data)

    def get(self, key):
        self.checked_out.append(self.engine.pool.checkedout())
        if self.barrier is not None:
            self.barrier.wait(timeout=10)
        return self.inner.get(key)


def _profile_on_its_own_session(engine, feed_id, blobs, errors, results):
    from core.steps.s02_profile import profile_plan, record_profile, run_profile
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.db import get_sessionmaker

    try:
        with get_sessionmaker(engine)() as session:
            plan = profile_plan(session, feed_id=feed_id, catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE))
            session.rollback()  # the read ends: no connection during DuckDB
            attempt = run_profile(plan, blob_store=blobs)
            results.append(record_profile(session, attempt, profiled_by="dev-backend-team").profile.version)
            session.commit()
    except Exception as exc:  # noqa: BLE001 (reported by the test)
        errors.append(exc)


def test_no_connection_is_held_during_a_profiling_run(own_schema, tmp_path):
    from ports.storage.local import LocalBlobStore

    blobs = _WatchedBlobs(LocalBlobStore(tmp_path / "blob"), own_schema)
    feed_id = _lifecycle_with_a_file(own_schema, blobs)
    errors, results = [], []
    _profile_on_its_own_session(own_schema, feed_id, blobs, errors, results)
    assert (errors, results, blobs.checked_out) == ([], [1], [0])


async def test_no_connection_is_held_during_the_profile_endpoint(own_schema, flow, tmp_path):
    """POST .../profile: the endpoint ends its read before DuckDB runs. The step-level test above calls the
    step functions itself, so only this test sees a change in the endpoint (checkpoint 3 review)."""
    from apps.api.deps import get_blob_store_port
    from apps.api.main import app
    from ports.storage.local import LocalBlobStore

    async with flow() as f:
        await f.raised("volume", ("volume",))
        await f.step("find-source")
        blobs = _WatchedBlobs(LocalBlobStore(tmp_path / "blob"), own_schema)
        app.dependency_overrides[get_blob_store_port] = lambda: blobs
        await f.amaze("syn_exchange_volumes", "profile")
    assert blobs.checked_out == [0]


def test_two_profiles_of_one_feed_at_once_take_the_next_versions(own_schema, tmp_path):
    """Both runs meet at a barrier inside BlobStore.get(), then record at once. record_profile locks the feed
    row before it reads the next version, so they write versions 1 and 2: two successes, never a unique
    violation. (Two profiles are both legitimate, so neither is a 409.)"""
    from ports.storage.local import LocalBlobStore

    blobs = _WatchedBlobs(LocalBlobStore(tmp_path / "blob"), own_schema, barrier=threading.Barrier(2))
    feed_id = _lifecycle_with_a_file(own_schema, blobs.inner)
    errors, results = [], []
    threads = [threading.Thread(target=_profile_on_its_own_session, args=(own_schema, feed_id, blobs, errors, results))
               for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    assert sorted(results) == [1, 2]
    assert committed(own_schema, "SELECT version FROM feed_profiles ORDER BY version") == [(1,), (2,)]


def _run_at_once(work, count=2):
    """Run work(i) on `count` threads that start together; returns (results, errors), each a list."""
    barrier, results, errors = threading.Barrier(count), [], []

    def one(i):
        try:
            barrier.wait(timeout=10)
            results.append(work(i))
        except Exception as exc:  # noqa: BLE001 (returned to the test)
            errors.append(exc)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return results, errors


def _summarised_feed(engine, tmp_path, recommended="meets"):
    """The lifecycle feed with a profile and a pending summary, committed; returns its id."""
    from ports.db import get_sessionmaker
    from ports.storage.local import LocalBlobStore
    from tests.onboarded import profiled, summary

    feed_id = _lifecycle_with_a_file(engine, LocalBlobStore(tmp_path / "blob"))
    with get_sessionmaker(engine)() as session:
        summary(session, profiled(session, feed_id), recommended=recommended)
        session.commit()
    return feed_id


def test_two_signoffs_at_once_give_one_success_and_one_409(own_schema, tmp_path, monkeypatch):
    """What keeps two sign-offs apart is record_decision's lock on the summary's proposal row (FOR UPDATE):
    the second finds the summary decided (ProposalAlreadyDecided, 409). Never a unique violation on
    (feed_id, version). sign_off's source and feed locks are there for the lock order and the stage change,
    not for this race: with both removed this test still passes (plan, section 17, checkpoint 2). The
    profile read is made slow, so both reach the decision together when nothing else keeps them apart."""
    from core.repositories.errors import ProposalAlreadyDecided
    from core.repositories.feed_profiles import FeedProfileRepository

    _slow(monkeypatch, FeedProfileRepository, "latest")
    from core.steps.s03_signoff import sign_off
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.db import get_sessionmaker
    from ports.notify.inapp import InAppNotifier
    from tests.conftest import dev_user_for

    feed_id = _summarised_feed(own_schema, tmp_path)

    def work(_):
        with get_sessionmaker(own_schema)() as session:
            result = sign_off(session, feed_id=feed_id, user=dev_user_for("backend_team"), outcome="meets", gaps=[],
                              reasons=[], catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE),
                              notifier=InAppNotifier(session), backend_team=["dev-backend-team"])
            session.commit()
            return result.outcome

    results, errors = _run_at_once(work)
    assert results == ["meets"]
    assert [type(e) for e in errors] == [ProposalAlreadyDecided]
    assert committed(own_schema, "SELECT version, outcome FROM feed_signoffs") == [(1, "meets")]


def _slow(monkeypatch, cls, method, cap=5.0, *, after=False) -> threading.Event:
    """Make one read slow, so two requests that are not kept apart by a lock both pass it before either writes.
    The window is open until an event shows the other side is there (no fixed sleep): a second thread has entered
    the same method, or another backend is waiting on a lock this backend holds. `cap` is the longest it stays open
    when neither happens (the test then goes on, as the old fixed sleep did). after: hold after the read, so what it
    read can go stale before the write. Returns an event set inside the slowed read: whoever calls it first is
    there, holding its locks."""
    original = getattr(cls, method)
    entered = threading.Event()
    threads: set[int] = set()

    def window(self):
        threads.add(threading.get_ident())
        entered.set()
        bind = self._session.get_bind()
        engine = getattr(bind, "engine", bind)
        pid = self._session.connection().exec_driver_sql("SELECT pg_backend_pid()").scalar()
        deadline = time.monotonic() + cap
        while time.monotonic() < deadline:
            if len(threads) >= 2 or _wait_for_lock_on(engine, pid, timeout=0.05):
                return
        pytest.fail("window closed: the other side never arrived")

    def slow(self, *args, **kwargs):
        if not after:
            window(self)
        result = original(self, *args, **kwargs)
        if after:
            window(self)
        return result

    monkeypatch.setattr(cls, method, slow)
    return entered


def _held(monkeypatch, cls, name):
    """Hold one method until the test releases it (no fixed sleep). Returns (entered, release, holder): `entered` is
    set inside the held call, holder["pid"] is the backend pid of the session it runs in, and the call then waits on
    `release` (15 s at most, then it raises, so a test that never releases fails loudly)."""
    original = getattr(cls, name)
    entered, release, holder = threading.Event(), threading.Event(), {}

    def held(self, *args, **kwargs):
        holder["pid"] = self._session.connection().exec_driver_sql("SELECT pg_backend_pid()").scalar()
        entered.set()
        if not release.wait(15):
            raise AssertionError(f"{cls.__name__}.{name} was never released")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(cls, name, held)
    return entered, release, holder


def _wait_for_lock_on(engine, pid: int, timeout: float = 10.0) -> bool:
    """Poll pg_stat_activity (own autocommit connection, every 50 ms) until another backend waits on a lock that
    backend `pid` holds. False after the timeout."""
    deadline = time.monotonic() + timeout
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        while time.monotonic() < deadline:
            waiting = conn.exec_driver_sql(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                "AND %s = ANY(pg_blocking_pids(pid))", (pid,)).scalar()
            if waiting:
                return True
            time.sleep(0.05)
    return False


def _first_then_second(first, second, entered: threading.Event):
    """Run first() on a thread; start second() on another once `entered` is set inside first's slowed read.
    Returns {name: result or error, "overlap": second started while first was still running}."""
    out, finished = {}, {}

    def run(name, work):
        try:
            out[name] = work()
        except Exception as exc:  # noqa: BLE001 (returned to the test)
            out[name] = exc
        finished[name] = time.monotonic()

    threads = [threading.Thread(target=run, args=("first", first)), threading.Thread(target=run, args=("second", second))]
    threads[0].start()
    assert entered.wait(timeout=10), "the first never reached its slowed read"
    second_started = time.monotonic()
    threads[1].start()
    for thread in threads:
        thread.join(timeout=30)
    out["overlap"] = "first" in finished and second_started < finished["first"]
    return out


def _in_session(engine, work):
    from ports.db import get_sessionmaker

    def run():
        with get_sessionmaker(engine)() as session:
            result = work(session)
            session.commit()
            return result

    return run


def _reject(engine, feed_id, reasons=("No vendor agreement on file",)):
    from core.steps.s03_signoff import sign_off
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.notify.inapp import InAppNotifier
    from tests.conftest import dev_user_for

    return _in_session(engine, lambda s: sign_off(
        s, feed_id=feed_id, user=dev_user_for("backend_team"), outcome="rejected", gaps=[], reasons=list(reasons),
        catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE), notifier=InAppNotifier(s),
        backend_team=["dev-backend-team"]).outcome)


def _summarise_for_rejection(engine, feed_id):
    from ports.db import get_sessionmaker
    from tests.onboarded import profiled, summary

    with get_sessionmaker(engine)() as session:
        summary(session, profiled(session, uuid.UUID(str(feed_id))), recommended="rejected")
        session.commit()


async def test_a_pick_and_a_rejection_of_one_source_at_once_leave_nobody_on_a_rejected_feed(own_schema, flow,
                                                                                           monkeypatch):
    """The rejection holds the source lock and the feed (its profile read slowed); a pick of the same source
    by another requirement waits for the source lock, then finds it rejected (SourceRejected, 409)."""
    from core.repositories.errors import SourceRejected
    from core.repositories.feed_profiles import FeedProfileRepository
    from core.steps.s3_pick import pick_source
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from tests.conftest import dev_user_for

    vendor_code = "syn_vendor_eod_prices"
    async with flow() as f:
        vendor = (await f.listed())[vendor_code]
        await f.step("pick", {"proposal_id": vendor["proposal_id"], "accepted_conditions": vendor["source"]["conditions"]})
        later = (await f.listed("open price again"))[vendor_code]
        await f.amaze(vendor_code, "profile")
    _summarise_for_rejection(own_schema, f.feed_id)
    entered = _slow(monkeypatch, FeedProfileRepository, "latest")
    pick = _in_session(own_schema, lambda s: pick_source(
        s, requirement_id=uuid.UUID(f.id), user=dev_user_for("requester"), proposal_id=uuid.UUID(later["proposal_id"]),
        accepted_conditions=_conditions(later), catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE)).outcome)
    out = _first_then_second(_reject(own_schema, f.feed_id), pick, entered)
    assert out["overlap"], out
    assert out["first"] == "rejected", out
    assert isinstance(out["second"], SourceRejected), out
    assert committed(own_schema, "SELECT stage FROM feeds WHERE code = :c", c=vendor_code) == [("rejected",)]
    assert committed(own_schema, """
        SELECT count(*) FROM source_choices c
         WHERE c.version = (SELECT max(version) FROM source_choices x WHERE x.requirement_id = c.requirement_id)
           AND c.action = 'selected' AND c.feed_id = (SELECT id FROM feeds WHERE code = :c)""", c=vendor_code) == [(0,)]


async def _second_while_first_runs(first_request, second_request, entered):
    """Send the first request; send the second once `entered` is set inside the first's slowed read, while
    the first is still running. Returns (first response, second response)."""
    first = asyncio.create_task(first_request())
    assert await asyncio.to_thread(entered.wait, 10), "the first request never reached its slowed read"
    assert not first.done(), "no overlap: the first request had already finished"
    second = await second_request()
    return await first, second


async def test_two_signoffs_at_once_through_the_api_give_200_and_409(own_schema, flow, monkeypatch):
    """The endpoint, not only the step: the second sign-off is sent while the first holds its locks (its
    profile read slowed). One 200, one 409 (ProposalAlreadyDecided), never a 500; one sign-off committed."""
    from core.repositories.feed_profiles import FeedProfileRepository

    async with flow() as f:
        await f.raised("volume", ("volume",))
        await f.step("find-source")
        await f.amaze("syn_exchange_volumes", "profile")
        await f.amaze("syn_exchange_volumes", "profile/summary")
        entered = _slow(monkeypatch, FeedProfileRepository, "latest")
        url = f"/api/amaze/feeds/{f.feed_id}/signoff"

        def sign():
            return f.client.post(url, headers=BLAKE, json={"outcome": "meets"})

        first, second = await _second_while_first_runs(sign, sign, entered)
    assert (first.status_code, second.status_code) == (200, 409), (first.text, second.text)
    assert "already approved" in second.json()["detail"]
    assert committed(own_schema, "SELECT version, outcome FROM feed_signoffs") == [(1, "meets")]


async def test_a_pick_and_a_rejection_at_once_through_the_api_give_no_500(own_schema, flow, monkeypatch):
    """The endpoints, not only the steps: the rejection holds the source lock and the feed (its profile read
    slowed); a pick of the same source by another requirement is sent then. The rejection 200, the pick
    409 (SourceRejected); nobody is left on the rejected feed."""
    from core.repositories.feed_profiles import FeedProfileRepository

    vendor_code = "syn_vendor_eod_prices"
    async with flow() as f:
        vendor = (await f.listed())[vendor_code]
        await f.step("pick", {"proposal_id": vendor["proposal_id"], "accepted_conditions": vendor["source"]["conditions"]})
        later = (await f.listed("open price again"))[vendor_code]
        await f.amaze(vendor_code, "profile")
        await f.amaze(vendor_code, "profile/summary")
        entered = _slow(monkeypatch, FeedProfileRepository, "latest")

        def reject():
            return f.client.post(f"/api/amaze/feeds/{f.feed_id}/signoff", headers=BLAKE,
                                 json={"outcome": "rejected", "reasons": ["No vendor agreement on file"]})

        def pick():
            return f.client.post(f"/api/consumer/requirements/{f.id}/pick", headers=RILEY,
                                 json={"proposal_id": later["proposal_id"],
                                       "accepted_conditions": later["source"]["conditions"]})

        rejected, picked = await _second_while_first_runs(reject, pick, entered)
    assert (rejected.status_code, picked.status_code) == (200, 409), (rejected.text, picked.text)
    assert "rejected by the backend team" in picked.json()["detail"]
    assert committed(own_schema, "SELECT stage FROM feeds WHERE code = :c", c=vendor_code) == [("rejected",)]
    assert committed(own_schema, "SELECT status FROM requirements WHERE id = :id", id=f.id) == [
        ("awaiting_source_choice",)]


def _conditions(candidate):
    from ports.connectors.catalogue import SourceConditions

    return SourceConditions.model_validate(candidate["source"]["conditions"])


def _daily_fetch(engine, tmp_path):
    from ports.config import REPO_ROOT
    from ports.connectors.local_file import LocalFileConnector

    job = _daily(engine, tmp_path, lambda name: LocalFileConnector(REPO_ROOT / "fixtures" / "sources"))
    return lambda: job.run()


async def test_a_rejection_and_the_daily_fetch_of_one_feed_at_once_do_not_deadlock(own_schema, flow, tmp_path,
                                                                                   monkeypatch):
    """The fetch holds the feed (slowed just after its lock); the rejection starts, waits for the feed, and
    runs after. Both take the feed before any requirement, so neither deadlocks; both commit."""
    from core.repositories.source_fetches import SourceFetchRepository

    vendor_code = "syn_vendor_eod_prices"
    async with flow() as f:
        vendor = (await f.listed())[vendor_code]
        await f.step("pick", {"proposal_id": vendor["proposal_id"], "accepted_conditions": vendor["source"]["conditions"]})
        await f.amaze(vendor_code, "profile")
    _summarise_for_rejection(own_schema, f.feed_id)
    entered = _slow(monkeypatch, SourceFetchRepository, "latest")  # record_fetch: after the feed lock
    out = _first_then_second(_daily_fetch(own_schema, tmp_path), _reject(own_schema, f.feed_id), entered)
    assert out == {"first": {vendor_code: "fetched"}, "second": "rejected", "overlap": True}, out
    # released by the rejection; the backup is still listed
    assert committed(own_schema, "SELECT status FROM requirements WHERE id = :id", id=f.id) == [("awaiting_source_choice",)]


async def test_a_rejection_and_a_requester_release_of_one_requirement_at_once_do_not_deadlock(own_schema, flow,
                                                                                             monkeypatch):
    """The requester releases the source (slowed while the requirement is locked); the rejection waits for
    that requirement, finds it released meanwhile and skips it. Both commit; the feed is rejected."""
    from core.repositories.source_choices import SourceChoiceRepository
    from core.steps.release import release_source
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.notify.inapp import InAppNotifier
    from tests.conftest import dev_user_for

    backup_code = "syn_backup_eod_prices"
    async with flow() as f:
        backup = (await f.listed())[backup_code]  # its file is missing: source_down, source_selected
        await f.step("pick", {"proposal_id": backup["proposal_id"], "accepted_conditions": backup["source"]["conditions"]})
        feeds = (await f.client.get("/api/amaze/feeds", headers=BLAKE)).json()
    feed_id = next(x["id"] for x in feeds if x["code"] == backup_code)
    _summarise_for_rejection(own_schema, feed_id)  # a profile on a fetched row written for the test
    entered = _slow(monkeypatch, SourceChoiceRepository, "record_release")
    release = _in_session(own_schema, lambda s: release_source(
        s, requirement_id=uuid.UUID(f.id), reason="requester_asked", user=dev_user_for("requester"),
        catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE), notifier=InAppNotifier(s),
        backend_team=["dev-backend-team"]).reason)
    out = _first_then_second(release, _reject(own_schema, feed_id), entered)
    assert out == {"first": "requester_asked", "second": "rejected", "overlap": True}, out
    assert committed(own_schema, "SELECT stage FROM feeds WHERE id = :id", id=feed_id) == [("rejected",)]
    assert committed(own_schema, "SELECT version, action, reason FROM source_choices WHERE requirement_id = :id "
                                 "ORDER BY version", id=f.id) == [(1, "selected", None), (2, "released", "requester_asked")]


async def test_a_profile_during_a_signoff_waits_for_it_and_never_gives_a_500(own_schema, tmp_path, monkeypatch):
    """The sign-off locks the feed, reads the latest profile (slowed just after the read) and holds the lock;
    a profile of the same feed starts then, and its record_profile waits for that lock. So the sign-off
    succeeds on profile 1 and the profile is then version 2. Without the feed lock the profile commits first,
    the sign-off signs a profile that is no longer the latest, and the database refuses it (a raw
    IntegrityError: a 500)."""
    from core.repositories.feed_profiles import FeedProfileRepository
    from core.steps.s02_profile import profile_plan, record_profile, run_profile
    from core.steps.s03_signoff import sign_off
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.notify.inapp import InAppNotifier
    from ports.storage.local import LocalBlobStore
    from tests.conftest import dev_user_for

    feed_id = _summarised_feed(own_schema, tmp_path)
    blobs = LocalBlobStore(tmp_path / "blob")
    catalogue = SourceCatalogue.load(DEFAULT_CATALOGUE)
    entered = _slow(monkeypatch, FeedProfileRepository, "latest", after=True)

    def profile(session):
        plan = profile_plan(session, feed_id=feed_id, catalogue=catalogue)
        session.rollback()
        return record_profile(session, run_profile(plan, blob_store=blobs), profiled_by="dev-backend-team").profile.version

    signoff = _in_session(own_schema, lambda s: sign_off(
        s, feed_id=feed_id, user=dev_user_for("backend_team"), outcome="meets", gaps=[], reasons=[],
        catalogue=catalogue, notifier=InAppNotifier(s), backend_team=["dev-backend-team"]).outcome)
    out = _first_then_second(signoff, _in_session(own_schema, profile), entered)
    assert out == {"first": "meets", "second": 2, "overlap": True}, out
    assert committed(own_schema, "SELECT s.version, p.version FROM feed_signoffs s "
                                 "JOIN feed_profiles p ON p.id = s.profile_id") == [(1, 1)]


@pytest.mark.serial
async def test_a_pick_and_a_fetch_of_the_same_feed_at_once_both_succeed(own_schema, flow, tmp_path, monkeypatch, within):
    """The daily fetch holds the feed (FOR NO KEY UPDATE, slowed just after its lock); another requirement
    picks the same source: its source_choices insert takes FOR KEY SHARE on the feed, which does not wait.
    No deadlock; both commit."""
    from core.repositories.source_fetches import SourceFetchRepository
    from core.steps.s3_pick import pick_source
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from tests.conftest import dev_user_for

    vendor_code = "syn_vendor_eod_prices"
    async with flow() as f:
        vendor = (await f.listed())[vendor_code]
        await f.step("pick", {"proposal_id": vendor["proposal_id"], "accepted_conditions": vendor["source"]["conditions"]})
        later = (await f.listed("open price again"))[vendor_code]
    # The pick does not wait for the fetch (FOR KEY SHARE), so the fetch is held until the pick's rows are committed,
    # seen from another connection; no sleep decides the order.
    entered, release, _ = _held(monkeypatch, SourceFetchRepository, "latest")
    count_sql = "SELECT count(*) FROM source_choices WHERE requirement_id = :id"
    [(choices_before,)] = committed(own_schema, count_sql, id=f.id)
    pick = _in_session(own_schema, lambda s: pick_source(
        s, requirement_id=uuid.UUID(f.id), user=dev_user_for("requester"), proposal_id=uuid.UUID(later["proposal_id"]),
        accepted_conditions=_conditions(later), catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE)).outcome)
    pick_committed = {}

    def release_when_the_pick_has_committed():
        try:
            if not entered.wait(10):
                return
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if committed(own_schema, count_sql, id=f.id) != [(choices_before,)]:
                    pick_committed["yes"] = True
                    return
                time.sleep(0.05)
        finally:
            release.set()

    releaser = threading.Thread(target=release_when_the_pick_has_committed)
    releaser.start()
    started = time.monotonic()
    out = _first_then_second(_daily_fetch(own_schema, tmp_path), pick, entered)
    releaser.join(timeout=30)
    assert pick_committed, "the pick never committed while the fetch was held"
    assert out == {"first": {vendor_code: "fetched"}, "second": "source_picked", "overlap": True}, out
    # the pick committed while the fetch waited; the fetch then read who selects the feed, so it is onboarding
    assert committed(own_schema, "SELECT status FROM requirements WHERE id = :id", id=f.id) == [("onboarding",)]
    within(time.monotonic() - started, 5)


# ---------------------------------------------------------------- a locked read is fresh (independent review, finding 8)


def _rows_for_lock_tests(engine):
    """A requirement, a candidate feed and a pending proposal, committed; returns their ids."""
    from core.proposal_log import ProposalLog
    from core.repositories.feeds import FeedRepository
    from core.repositories.proposals import ProposalRepository
    from core.repositories.requirements import RequirementRepository
    from ports.db import get_sessionmaker
    from ports.llm.base import LLMResult
    from tests.onboarded import _Summary

    with get_sessionmaker(engine)() as session:
        requirement = RequirementRepository(session).create(requester_id="dev-requester", title="volume",
                                                            element_keys=["volume"])
        feed = FeedRepository(session).create_candidate(code="syn_lock_check", name="Lock check")
        result = LLMResult(output=_Summary(recommended_outcome="meets"), provider="test", model="test",
                           model_version="0", prompt_id="profiler", prompt_version="v1", latency_ms=0, raw_ref=None)
        entry = ProposalLog(session).record(agent_name="ProfilerAgent", input_ref="test://lock", result=result)
        proposal = ProposalRepository(session).create(
            proposal_log_id=entry.id, kind="mapping", autonomy="A2", required_approver_roles=["data_steward"],
            feed_id=feed.id,  # 0017: a mapping proposal has a feed
            payload={"note": "synthetic", "source_field": "qty"})  # 0016: a mapping proposal names its column
        session.commit()
        return {"requirement": requirement.id, "feed": feed.id, "proposal": proposal.id}


CHANGES = {  # what another connection commits after the row was loaded
    "feed": ("feed", "UPDATE feeds SET name = 'Changed meanwhile' WHERE id = :id"),
    "proposal": ("proposal", "UPDATE proposals SET status = 'approved', decided_at = now() WHERE id = :id"),
    "requirement": ("requirement", "UPDATE requirements SET status = 'source_selected' WHERE id = :id"),
    "source_choices_requirement": ("requirement", "UPDATE requirements SET title = 'changed meanwhile' WHERE id = :id"),
}


@pytest.mark.parametrize("case", list(CHANGES))
def test_a_locked_read_sees_a_change_committed_after_the_row_was_loaded(own_schema, case):
    """Without populate_existing, with_for_update() locks the row but the session hands back the attributes
    it loaded earlier (the identity map), so 'lock, then check again' would check stale data. Each case
    holds the row loaded first, as a step that read it unlocked would."""
    from core.repositories.errors import ProposalAlreadyDecided
    from core.repositories.feeds import FeedRepository
    from core.repositories.proposals import ProposalRepository
    from core.repositories.requirements import RequirementRepository
    from core.repositories.source_choices import SourceChoiceRepository
    from core.repositories.tables import FeedRow, ProposalRow, RequirementRow
    from ports.db import get_sessionmaker
    from sqlalchemy import text
    from tests.conftest import dev_user_for

    ids = _rows_for_lock_tests(own_schema)
    which, sql = CHANGES[case]
    with get_sessionmaker(own_schema)() as session:
        held = session.get({"feed": FeedRow, "proposal": ProposalRow, "requirement": RequirementRow}[which], ids[which])
        with own_schema.begin() as other:
            other.execute(text(sql), {"id": ids[which]})
        if case == "feed":
            assert FeedRepository(session).lock(ids["feed"]).name == "Changed meanwhile"
        elif case == "proposal":
            with pytest.raises(ProposalAlreadyDecided):
                ProposalRepository(session).record_decision(ids["proposal"], user=dev_user_for("data_steward"),
                                                            decision="approved")
        elif case == "requirement":
            assert RequirementRepository(session).lock(ids["requirement"]).status == "source_selected"
        else:
            SourceChoiceRepository(session)._require_requirement(ids["requirement"])  # its lock, before a version
            assert held.title == "changed meanwhile"
        session.rollback()
    assert held is not None


def test_two_registrations_at_once_give_one_success_and_one_409(own_schema, tmp_path, monkeypatch):
    """register_feed locks the feed row before it reads the stage, the sign-off and the next version: the
    second waits, then finds the feed registered (FeedNotACandidate, 409). Never a unique violation. The
    sign-off read is made slow, so without the lock both would pass it and write version 1."""
    from core.repositories.feed_signoffs import FeedSignoffRepository

    _slow(monkeypatch, FeedSignoffRepository, "latest")
    from core.repositories.errors import FeedNotACandidate
    from core.steps.s04_register import register_feed
    from ports.connectors.catalogue import DEFAULT_CATALOGUE, SourceCatalogue
    from ports.db import get_sessionmaker
    from ports.identity.dev import DevIdentity
    from ports.notify.inapp import InAppNotifier
    from tests.conftest import dev_user_for
    from tests.onboarded import signed_off

    from ports.storage.local import LocalBlobStore

    feed_id = _lifecycle_with_a_file(own_schema, LocalBlobStore(tmp_path / "blob"))
    with get_sessionmaker(own_schema)() as session:
        signed_off(session, feed_id)
        session.commit()

    def work(i):
        with get_sessionmaker(own_schema)() as session:
            result = register_feed(session, feed_id=feed_id, user=dev_user_for("backend_team"), owner_id="dev-data-owner",
                                   visibility="open", catalogue=SourceCatalogue.load(DEFAULT_CATALOGUE),
                                   identity=DevIdentity(), notifier=InAppNotifier(session))
            session.commit()
            return result.outcome

    results, errors = _run_at_once(work)
    assert results == ["registered"]
    assert [type(e) for e in errors] == [FeedNotACandidate]
    assert committed(own_schema, "SELECT version, owner_id FROM feed_registrations") == [(1, "dev-data-owner")]


# ---------------------------------------------------------------- phase 5: steps 05 and 06 (plan, assumption 46)


class HeldProvider:
    """The mock provider. Its first call sets `entered` and waits for `release`: the test does something
    else while that call is in progress (an event, not a sleep). Later calls answer at once."""

    name = "mock"

    def __init__(self):
        self.entered, self.release, self._lock, self.calls = threading.Event(), threading.Event(), threading.Lock(), 0

    def complete(self, **kwargs):
        with self._lock:
            self.calls += 1
            first = self.calls == 1
        if first:
            self.entered.set()
            assert self.release.wait(timeout=20), "the test never released the first call"
        return MockProvider().complete(**kwargs)


def _in_thread(work):
    """Start work() on a thread; returns (thread, out) where out["result"] or out["error"] is set at the end."""
    out = {}

    def run():
        try:
            out["result"] = work()
        except Exception as exc:  # noqa: BLE001 (returned to the test)
            out["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def test_no_connection_is_held_during_the_glossary_job(own_schema, tmp_path):
    """Note 3: the worker claims and commits, reads and ends the read, then calls the model."""
    run_id = queued_run(own_schema, bond_feed(own_schema))
    provider = WatchingProvider(own_schema)
    assert glossary_worker(own_schema, tmp_path, provider).drain() == {uuid.UUID(run_id): "done"}
    assert provider.checked_out == [0]


def test_two_workers_at_once_run_a_queued_run_once(own_schema, tmp_path):
    """The second worker starts while the first is in its model call: the run is running with a lease that
    has not passed, so the second claims nothing. One call, one attempt."""
    run_id = uuid.UUID(queued_run(own_schema, bond_feed(own_schema)))
    provider = HeldProvider()
    thread, first = _in_thread(lambda: glossary_worker(own_schema, tmp_path, provider).drain())
    assert provider.entered.wait(timeout=10), "the first worker never called the model"
    second = glossary_worker(own_schema, tmp_path, provider).drain()
    provider.release.set()
    thread.join(timeout=30)
    assert (first, second) == ({"result": {run_id: "done"}}, {})
    assert committed(own_schema, "SELECT status, attempt FROM glossary_runs") == [("done", 1)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log WHERE agent_name = 'GlossaryBuilderAgent'") == [(1,)]


async def test_two_requests_for_a_run_of_one_feed_give_one_active_run(own_schema, flow, monkeypatch):
    """The second request is sent while the first holds the feed row (its profile read slowed): it waits,
    then gets the active run. One row, one created."""
    from core.repositories.feed_profiles import FeedProfileRepository

    feed_id = bond_feed(own_schema)
    async with flow() as f:
        entered = _slow(monkeypatch, FeedProfileRepository, "latest")

        def ask():
            return f.client.post(f"/api/amaze/feeds/{feed_id}/glossary/run", headers=GLENN, json={})

        first, second = await _second_while_first_runs(ask, ask, entered)
    assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
    assert (first.json()["created"], second.json()["created"]) == (True, False)
    assert first.json()["run"]["id"] == second.json()["run"]["id"]
    assert committed(own_schema, "SELECT count(*) FROM glossary_runs") == [(1,)]


def test_a_late_answer_after_the_lease_writes_nothing_and_is_discarded(own_schema, tmp_path):
    """The first worker's lease has passed while it waits for the model (lease_seconds=-60); a second
    worker takes the run (attempt 2) and finishes it. The first answer then finds the run no longer its own:
    RunSuperseded, a discard row, no proposal."""
    run_id = uuid.UUID(queued_run(own_schema, bond_feed(own_schema)))
    provider = HeldProvider()
    thread, late = _in_thread(lambda: glossary_worker(own_schema, tmp_path, provider, lease_seconds=-60).drain())
    assert provider.entered.wait(timeout=10), "the first worker never called the model"
    second = glossary_worker(own_schema, tmp_path, provider).drain()
    provider.release.set()
    thread.join(timeout=30)
    assert (second, late) == ({run_id: "done"}, {"result": {run_id: "superseded"}})
    assert committed(own_schema, "SELECT status, attempt FROM glossary_runs") == [("done", 2)]
    assert committed(own_schema, "SELECT count(*) FROM proposals WHERE kind = 'glossary_element'") == [(2,)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log WHERE agent_name = 'GlossaryBuilderAgent'") == [(2,)]
    # discarded by the run's attempt check, not later by the pending-proposal index (section 17)
    [(reason,)] = committed(own_schema, "SELECT reason FROM proposal_log_discards")
    assert reason.startswith("RunSuperseded: "), reason


async def test_after_a_restart_a_queued_run_and_an_expired_one_are_run(own_schema, tmp_path):
    """Note 3 (assumption 11): rows left by the last process. One run was running when its worker stopped
    (its lease has passed), one was queued. The API's start-up kick runs both."""
    from core.repositories.glossary_runs import GlossaryRunRepository
    from ports.config import Settings
    from ports.db import get_sessionmaker
    from tests.conftest import running_app

    expired = uuid.UUID(queued_run(own_schema, bond_feed(own_schema, "syn_bond_terms_a")))
    with get_sessionmaker(own_schema)() as session:
        assert GlossaryRunRepository(session).claim(lease_seconds=-60).id == expired  # its worker stopped here
        session.commit()
    waiting = uuid.UUID(queued_run(own_schema, bond_feed(own_schema, "syn_bond_terms_b")))

    worker, drained, out = glossary_worker(own_schema, tmp_path), threading.Event(), {}

    class Watched:
        def drain(self):
            out.update(worker.drain())
            drained.set()
            return out

        def lease_wait(self):
            return worker.lease_wait()

    async with running_app(engine=own_schema, settings=Settings(_env_file=None), glossary_runs=Watched()):
        assert await asyncio.to_thread(drained.wait, 15), "the start-up kick never ran the worker"
    assert out == {expired: "done", waiting: "done"}
    assert committed(own_schema, "SELECT id, status, attempt FROM glossary_runs ORDER BY attempt") == [
        (waiting, "done", 1), (expired, "done", 2)]


async def test_after_a_restart_a_run_with_a_live_lease_is_run_when_its_lease_passes(own_schema, tmp_path,
                                                                                      monkeypatch):
    """Review finding 2: a run was running when its worker stopped, and its lease has not passed when the API
    starts again. The start-up kick claims nothing, sees the live lease and schedules one more kick just after
    it; the run then completes on attempt 2 with no other kick (no request is sent). A 1 s lease and a 0.2 s
    grace instead of 2 s and 1 s: the same order of events in 1.2 s, not 3 (phase 6 plan, task 3)."""
    from apps.api import jobs
    from core.repositories.glossary_runs import GlossaryRunRepository
    from ports.config import Settings
    from ports.db import get_sessionmaker
    from tests.conftest import running_app

    monkeypatch.setattr(jobs, "LEASE_GRACE_SECONDS", 0.2)
    run_id = uuid.UUID(queued_run(own_schema, bond_feed(own_schema)))
    with get_sessionmaker(own_schema)() as session:
        assert GlossaryRunRepository(session).claim(lease_seconds=1).id == run_id  # its worker stopped here
        session.commit()
    worker, finished, drains = glossary_worker(own_schema, tmp_path), threading.Event(), []

    class Watched:
        def drain(self):
            drains.append(worker.drain())
            if drains[-1]:
                finished.set()
            return drains[-1]

        def lease_wait(self):
            return worker.lease_wait()

    async with running_app(engine=own_schema, settings=Settings(_env_file=None), glossary_runs=Watched()):
        assert await asyncio.to_thread(finished.wait, 8), "no kick came after the lease passed"
    assert drains == [{}, {run_id: "done"}]  # the start-up kick found the lease live; the later one ran it
    assert committed(own_schema, "SELECT status, attempt FROM glossary_runs") == [("done", 2)]


async def test_two_mapping_requests_of_one_feed_at_once_give_200_and_409(own_schema, flow):
    """The second Propose mappings is sent while the first waits for the model; it proposes and commits.
    The first answer then finds pending proposals for its columns: 409 (MappingAlreadyProposed), a discard
    row, nothing else written."""
    feed_id = bond_feed(own_schema)
    provider = HeldProvider()
    url = f"/api/amaze/feeds/{feed_id}/mappings/propose"
    async with flow() as f:
        use_provider(provider)
        first = asyncio.create_task(f.client.post(url, headers=SAM, json={}))
        assert await asyncio.to_thread(provider.entered.wait, 10), "the first request never called the model"
        second = await f.client.post(url, headers=SAM, json={})
        provider.release.set()
        first = await first
    assert (first.status_code, second.status_code) == (409, 200), (first.text, second.text)
    assert "pending mapping proposal" in first.json()["detail"]
    assert committed(own_schema, "SELECT count(*) FROM proposals WHERE kind = 'mapping'") == [(5,)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log WHERE agent_name = 'MappingAgent'") == [(2,)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log_discards") == [(1,)]


async def test_a_mapping_decided_during_another_propose_gives_409_and_a_discard_row(own_schema, flow):
    """Review finding 5: the first Propose mappings (every column) waits for the model. Meanwhile cpn is
    proposed on its own and approved, so no proposal is pending for it when the first answer comes. The first
    answer finds cpn mapped, which its input did not say: 409 (MappingChangedMeanwhile), a discard row, and
    no proposal that would map cpn again."""
    feed_id = bond_feed(own_schema)
    provider = HeldProvider()
    url = f"/api/amaze/feeds/{feed_id}/mappings/propose"
    async with flow() as f:
        use_provider(provider)
        first = asyncio.create_task(f.client.post(url, headers=SAM, json={}))
        assert await asyncio.to_thread(provider.entered.wait, 10), "the first request never called the model"
        second = await amaze_post(f.client, f"feeds/{feed_id}/mappings/propose", {"column": "cpn"})
        [cpn] = second["result"]["recommended"]
        await amaze_post(f.client, f"proposals/{cpn['proposal_id']}/decision", {"decision": "approved"})
        provider.release.set()
        first = await first
    assert first.status_code == 409, first.text
    assert "cpn" in first.json()["detail"] and "while the agent answered" in first.json()["detail"]
    assert committed(own_schema, "SELECT payload->>'source_field', status FROM proposals WHERE kind = 'mapping'") == [
        ("cpn", "approved")]
    assert committed(own_schema, "SELECT source_field, version FROM mappings") == [("cpn", 1)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log WHERE agent_name = 'MappingAgent'") == [(2,)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log_discards") == [(1,)]


async def test_two_decisions_of_one_mapping_at_once_give_200_and_409(own_schema, flow, monkeypatch):
    """The second approval is sent while the first holds the feed and proposal rows (its read of the
    feed's mappings slowed): it waits, then finds the proposal approved (409). One approval, one mapping."""
    from core.repositories.configuration import MappingRepository

    feed_id = bond_feed(own_schema)
    async with flow() as f:
        proposed = await amaze_post(f.client, f"feeds/{feed_id}/mappings/propose")
        cpn = next(r for r in proposed["result"]["recommended"] if r["source_field"] == "cpn")
        entered = _slow(monkeypatch, MappingRepository, "current_for_feed")

        def approve():
            return f.client.post(f"/api/amaze/proposals/{cpn['proposal_id']}/decision", headers=SAM,
                                 json={"decision": "approved"})

        first, second = await _second_while_first_runs(approve, approve, entered)
    assert (first.status_code, second.status_code) == (200, 409), (first.text, second.text)
    assert "already approved" in second.json()["detail"]
    assert committed(own_schema, "SELECT count(*) FROM approvals WHERE proposal_id = :p", p=cpn["proposal_id"]) == [(1,)]
    assert committed(own_schema, "SELECT source_field, version FROM mappings") == [("cpn", 1)]


async def test_two_alias_approvals_of_one_element_at_once_take_the_next_versions(own_schema, flow, monkeypatch):
    """Two glossary proposals on two feeds, each an alias of exchange_mic. The second approval is sent while
    the first holds the glossary lock (a pause just after its read of the element): it waits, then reads
    version 2 and writes version 3. Both 200; no unique violation."""
    from core.repositories.glossary import GlossaryRepository
    from ports.db import get_sessionmaker
    from tests.configured import alias, glossary_proposal

    with get_sessionmaker(own_schema)() as session:
        ids = [str(glossary_proposal(session, [alias("exchange_mic", name)], column=name).id)
               for name in ("venue_mic_code", "mic_of_venue")]
        session.commit()
    async with flow() as f:
        entered = _slow(monkeypatch, GlossaryRepository, "get_current", after=True)  # what it read can go stale

        def approve(proposal_id):
            return lambda: f.client.post(f"/api/amaze/proposals/{proposal_id}/decision", headers=GLENN,
                                         json={"decision": "approved"})

        first, second = await _second_while_first_runs(approve(ids[0]), approve(ids[1]), entered)
    assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
    rows = committed(own_schema, "SELECT version, aliases FROM glossary_elements WHERE key = 'exchange_mic' "
                                 "ORDER BY version")
    assert [(version, aliases[-2:]) for version, aliases in rows[1:]] == [
        (2, [rows[0][1][-1], "venue_mic_code"]), (3, ["venue_mic_code", "mic_of_venue"])]


# ---------------------------------------------------------------- phase 6: the three race pairs (plan, assumption 33)


async def test_two_rule_proposals_of_one_feed_at_once_give_200_and_409(own_schema, p6):
    """R1: the second Propose rules is sent while the first waits for the model; it proposes and commits. The first
    answer then finds pending rules of the same keys, which its input did not say: 409 (RulesAlreadyProposed), a
    discard row, nothing else written."""
    provider = HeldProvider()
    async with p6() as p:
        use_provider(provider)
        url = f"/api/amaze/feeds/{p.feed}/rules/propose"
        first = asyncio.create_task(p.client.post(url, headers=SAM, json={}))
        assert await asyncio.to_thread(provider.entered.wait, 10), "the first request never called the model"
        second = await p.client.post(url, headers=SAM, json={})
        provider.release.set()
        first = await first
    assert (first.status_code, second.status_code) == (409, 200), (first.text, second.text)
    assert "while the agent answered" in first.json()["detail"]
    assert committed(own_schema, "SELECT count(*) FROM proposals WHERE kind = 'rule'") == [(4,)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log WHERE agent_name = 'RuleRecommenderAgent'") == [
        (2,)]
    assert committed(own_schema, "SELECT count(*) FROM proposal_log_discards") == [(1,)]


async def test_the_owners_approval_and_the_checkers_rule_approval_at_once_never_pin_a_stale_rule_set(
        own_schema, p6, monkeypatch):
    """R2: the checker's approval stores a rule (slowed while it holds the feed row); the owner's go-live approval,
    sent meanwhile, waits for the feed row, then finds the rules changed since the summary: 409
    (ConfigurationChangedSinceSummary) and no go-live that pins a rule set other than the current one."""
    from datetime import date

    from core.repositories.configuration import RuleRepository
    from core.repositories.errors import ConfigurationChangedSinceSummary
    from core.steps.s09_rules import RuleStored, decide_rule
    from core.steps.s11_go_live import decide_go_live
    from ports.notify.inapp import InAppNotifier
    from tests.conftest import dev_user_for

    async with p6() as p:
        await call(p.client, f"feeds/{p.feed}/rules/propose", {}, headers=SAM)
        [(rule_id,)] = committed(own_schema, "SELECT id FROM proposals WHERE payload->>'rule_key' = "
                                             "'volume_not_negative'")
        await call(p.client, f"proposals/{rule_id}/decision", {"decision": "approved"}, headers=SAM)  # step 1
        summary_id = await go_live(p, approve=False)  # pins the rule set as it is now: no rule
    entered = _slow(monkeypatch, RuleRepository, "add_version")  # inside the checker's decision
    checker = _in_session(own_schema, lambda s: decide_rule(s, proposal_id=rule_id, user=dev_user_for("checker"),
                                                            decision="approved", note=None))
    owner = _in_session(own_schema, lambda s: decide_go_live(
        s, proposal_id=uuid.UUID(summary_id), user=dev_user_for("data_owner"), decision="approved", note=None,
        back_to_step=None, today=date.today(), hypercare_days=10, daily_run_utc="06:00", notifier=InAppNotifier(s),
        backend_team=[], operations=[], role_holders=lambda role: []))
    out = _first_then_second(checker, owner, entered)
    assert isinstance(out["first"], RuleStored), out["first"]
    assert isinstance(out["second"], ConfigurationChangedSinceSummary), out["second"]
    assert out["overlap"]
    assert committed(own_schema, "SELECT count(*) FROM feed_go_lives") == [(0,)]
    assert committed(own_schema, "SELECT count(*) FROM rules") == [(1,)]


async def test_the_jobs_load_and_load_now_of_one_feed_at_once_give_one_load_and_a_409(own_schema, p6, monkeypatch):
    """R3: the job's load is held in the engine (its received load is committed); operations' Load now meets it:
    409 (LoadInProgress). The job's load then finishes; there is one scheduled load."""
    import apps.api.jobs as jobs

    async with p6() as p:
        await go_live(p)
        entered, release, real = threading.Event(), threading.Event(), jobs.execute_load

        def held(plan, **kwargs):
            entered.set()
            assert release.wait(timeout=20), "the test never released the job's load"
            return real(plan, **kwargs)

        monkeypatch.setattr(jobs, "execute_load", held)
        thread, job = _in_thread(lambda: p.daily.load_feed(uuid.UUID(p.feed)))
        assert await asyncio.to_thread(entered.wait, 10), "the job's load never started"
        now = await p.client.post(f"/api/amaze/feeds/{p.feed}/loads", headers=OPAL, json={})
        release.set()
        thread.join(timeout=30)
    assert now.status_code == 409 and "load in progress" in now.json()["detail"], now.text
    assert job == {"result": "released"}  # was "loaded" before phase 7: the load is certified and released
    assert committed(own_schema, "SELECT status FROM loads WHERE purpose = 'scheduled'") == [("released",)]


# ---------------------------------------------------------------- phase 7: the stale clear (plan, assumption 41)


async def test_the_stale_clear_and_a_slow_writer_of_one_load_never_leave_records_under_an_abandoned_load(
        own_schema, p6, monkeypatch):
    """R4, clear first: the job's load A is held in the engine; the next load finds A stale (limit 0) and abandons
    it, then loads. A's late write finds it abandoned (LoadNotReceived) and writes nothing: A has no stage and no
    record; the second load is released."""
    import apps.api.jobs as jobs
    from core.repositories.errors import LoadNotReceived

    async with p6() as p:
        await go_live(p)
        p.daily.load_stale_minutes = 0
        entered, release, real, calls = threading.Event(), threading.Event(), jobs.execute_load, []

        def held(plan, **kwargs):
            calls.append(plan.load.id)
            if len(calls) == 1:  # only the first load is held
                entered.set()
                assert release.wait(timeout=20), "the test never released the first load"
            return real(plan, **kwargs)

        monkeypatch.setattr(jobs, "execute_load", held)
        thread, first = _in_thread(lambda: p.daily.load_feed(uuid.UUID(p.feed)))
        assert await asyncio.to_thread(entered.wait, 10), "the first load never reached the engine"
        second = await asyncio.to_thread(p.daily.load_feed, uuid.UUID(p.feed))
        release.set()
        thread.join(timeout=30)
    assert second == "released" and isinstance(first.get("error"), LoadNotReceived), (second, first)
    assert committed(own_schema, "SELECT status FROM loads WHERE purpose = 'scheduled' ORDER BY status") == [
        ("abandoned",), ("released",)]
    assert committed(own_schema, "SELECT count(*) FROM load_stages s JOIN loads l ON l.id = s.load_id "
                                 "WHERE l.status = 'abandoned'") == [(0,)]
    assert committed(own_schema, "SELECT count(*) FROM standard_records r JOIN loads l ON l.id = r.load_id "
                                 "WHERE l.status = 'abandoned'") == [(0,)]


async def test_a_writer_inside_its_finish_is_not_abandoned_by_a_stale_clear(own_schema, p6, monkeypatch):
    """R4, writer first: the load's finishing transaction holds the feed row (slowed in step 15); the next load's
    clear waits for it, finds the load released, and clears nothing. Exactly one of loaded or abandoned: released."""
    from core.repositories.certifications import LoadCertificationRepository

    async with p6() as p:
        await go_live(p)
        p.daily.load_stale_minutes = 0
        entered = _slow(monkeypatch, LoadCertificationRepository, "add")
        feed = uuid.UUID(p.feed)
        out = await asyncio.to_thread(_first_then_second, lambda: p.daily.load_feed(feed),
                                      lambda: p.daily.load_feed(feed), entered)
    assert out["first"] == "released" and out["second"] == "quarantined" and out["overlap"], out
    assert committed(own_schema, "SELECT status FROM loads WHERE purpose = 'scheduled' ORDER BY status") == [
        ("quarantined",), ("released",)]
    assert committed(own_schema, "SELECT count(*) FROM loads WHERE status = 'abandoned'") == [(0,)]


async def test_two_stale_clears_of_one_load_give_one_new_load_and_a_409(own_schema, p6, monkeypatch):
    """R5: a load left received 45 minutes ago. The job clears it and creates its load (slowed while it holds the
    feed row); operations' Load now waits for the feed row, then finds a younger received load: 409
    (LoadInProgress). One abandoned load and one new load."""
    from datetime import UTC, datetime, timedelta

    from core.repositories.loads import LoadRepository
    from ports.db import get_sessionmaker

    async with p6() as p:
        await go_live(p)
        [(go_live_id,)] = committed(own_schema, "SELECT id FROM feed_go_lives")
        with get_sessionmaker(own_schema)() as session:
            LoadRepository(session).create(feed_id=uuid.UUID(p.feed), file_ref="raw/old.csv", purpose="scheduled",
                                           go_live_id=go_live_id,
                                           received_at=datetime.now(UTC) - timedelta(minutes=45))
            session.commit()
        # held after the clear, holding the feed row, until the POST is seen waiting for a lock the job holds
        entered, release, holder = _held(monkeypatch, LoadRepository, "create")
        thread, job = _in_thread(lambda: p.daily.load_feed(uuid.UUID(p.feed)))
        try:
            assert await asyncio.to_thread(entered.wait, 10), "the job never reached its create"
            post = asyncio.create_task(p.client.post(f"/api/amaze/feeds/{p.feed}/loads", headers=OPAL, json={}))
            waiting = await asyncio.to_thread(_wait_for_lock_on, own_schema, holder["pid"])
        finally:
            release.set()
        assert waiting, "the second request never waited for a lock held by the job"
        now = await post
        thread.join(timeout=30)
    assert now.status_code == 409 and "load in progress" in now.json()["detail"], now.text
    assert job == {"result": "released"}
    assert committed(own_schema, "SELECT status FROM loads WHERE purpose = 'scheduled' ORDER BY status") == [
        ("abandoned",), ("released",)]
    assert committed(own_schema, "SELECT count(*) FROM notifications WHERE subject LIKE 'Load abandoned%'") == [(1,)]


# ---------------------------------------------------------------- phase 6: no connection held in a file read or a rule


async def test_no_connection_is_held_during_a_load_run(own_schema, p6, monkeypatch):
    """Assumption 34: pool.checkedout() == 0 in BlobStore.get() and in the sandbox, for the test load of go-live
    and for the job's scheduled load."""
    from core.engine.sandbox import Sandbox
    from ports.storage.local import LocalBlobStore as Blobs

    seen = {"get": [], "load_csv": [], "run_rule": []}

    def watch(cls, name):
        original = getattr(cls, name)

        def watched(self, *args, **kwargs):
            seen[name].append(own_schema.pool.checkedout())
            return original(self, *args, **kwargs)

        monkeypatch.setattr(cls, name, watched)

    watch(Blobs, "get")
    watch(Sandbox, "load_csv")
    watch(Sandbox, "run_rule")
    seen["profile_csv"] = []  # step 12 profiles the delivery with DuckDB, with no connection held (phase 7)
    import core.steps.s12_arrival as step_12

    real_profile = step_12.profile_csv

    def watched_profile(path):
        seen["profile_csv"].append(own_schema.pool.checkedout())
        return real_profile(path)

    monkeypatch.setattr(step_12, "profile_csv", watched_profile)
    async with p6() as p:
        await call(p.client, f"feeds/{p.feed}/rules/propose", {}, headers=SAM)
        [(rule_id,)] = committed(own_schema, "SELECT id FROM proposals WHERE payload->>'rule_key' = "
                                             "'volume_not_negative'")
        for headers in (SAM, CASEY):
            await call(p.client, f"proposals/{rule_id}/decision", {"decision": "approved"}, headers=headers)
        seen_before = {k: len(v) for k, v in seen.items()}
        await go_live(p)  # the test load: BlobStore.get, the sandbox, one rule
        gets_before = len(seen["get"])
        assert await asyncio.to_thread(p.daily.run) == {"syn_exchange_volumes": "fetched"}  # the scheduled load
        gets_after_load = len(seen["get"])
        # the rules propose call now also back-tests on the feed's own loads: BlobStore.get() after the model call
        again = await p.client.post(f"/api/amaze/feeds/{p.feed}/rules/propose", headers=SAM, json={})
        assert again.status_code == 200, again.text
    for name, counts in seen.items():
        assert counts, f"{name} was never called"
        assert set(counts) == {0}, (name, counts)
    assert len(seen["get"]) >= 2 and len(seen["run_rule"]) - seen_before["run_rule"] >= 2  # both loads ran the rule
    assert gets_after_load - gets_before == 2  # the scheduled load: step 12's read of the file, then the engine's
    assert len(seen["get"]) - gets_after_load >= 1  # the propose call's load_history read
    assert len(seen["profile_csv"]) == 1  # step 12 profiled the one scheduled delivery


async def test_no_connection_is_held_during_a_pipeline_run(own_schema, p6, monkeypatch):
    """Phase 7.17: POST .../pipeline-runs ends its read before git, DuckDB and the file work: pool.checkedout() == 0 in the
    commit, in the sandbox's rule check and in the test load's file read."""
    from core.engine.sandbox import Sandbox
    from ports.pipeline.local import LocalGitPipeline
    from ports.storage.local import LocalBlobStore as Blobs

    seen = {"commit": [], "get": [], "load_csv": []}

    def watch(cls, name, key):
        original = getattr(cls, name)

        def watched(self, *args, **kwargs):
            seen[key].append(own_schema.pool.checkedout())
            return original(self, *args, **kwargs)

        monkeypatch.setattr(cls, name, watched)

    watch(LocalGitPipeline, "commit", "commit")
    watch(Blobs, "get", "get")
    watch(Sandbox, "load_csv", "load_csv")
    async with p6() as p:
        run = await call(p.client, f"feeds/{p.feed}/pipeline-runs", {})
    assert run["outcome"] == "passed"
    for name, counts in seen.items():
        assert counts and set(counts) == {0}, (name, counts)


async def test_the_image_extraction_holds_no_connection_during_the_call_and_commits_its_rows(own_schema, tmp_path):
    """Phase 7.8, task 2.3: POST .../extract renders the pages and calls the TableExtractorAgent with
    pool.checkedout() == 0; the proposal and its call row are committed; confirm approves it and creates the feed
    in one committed transaction (the commit-visibility check of both endpoints, on the app's real sessions)."""
    from apps.api.deps import get_blob_store_port
    from apps.api.main import app
    from ports.config import Settings
    from ports.storage.local import LocalBlobStore
    from tests.conftest import running_app
    from tests.test_commit_visibility import committed as committed_rows
    from tests.test_intake_pdf import image_pdf

    blobs = LocalBlobStore(tmp_path / "blob")
    operator = {"X-Dev-User": "dev-operator"}
    provider = WatchingProvider(own_schema)
    async with running_app(engine=own_schema, settings=Settings(_env_file=None, dropzone_root=tmp_path / "dz")
                           ) as client:
        app.dependency_overrides[get_blob_store_port] = lambda: blobs
        use_provider(provider)
        stored = await client.post("/api/amaze/uploads", params={"filename": "scan.pdf"},
                                   headers={**operator, "Content-Type": "application/octet-stream"},
                                   content=image_pdf(1))
        assert stored.json()["outcome"] == "needs_image_extraction", stored.text
        upload_id = stored.json()["upload_id"]
        extracted = await client.post(f"/api/amaze/uploads/{upload_id}/extract", headers=operator,
                                      json={"filename": "scan.pdf"})
        assert extracted.status_code == 200, extracted.text
        assert committed_rows(own_schema, "SELECT kind, status, feed_id FROM proposals") == [
            ("extracted_table", "pending", None)]
        confirmed = await client.post(
            f"/api/amaze/uploads/{upload_id}/confirm", headers=operator,
            json={"filename": "scan.pdf", "feed_code": "scan_a", "feed_name": "Scan A", "sheet": None,
                  "header_row": None, "schedule": SCHEDULE, "extracted_proposal_id": extracted.json()["proposal_id"]})
        assert confirmed.status_code == 200, confirmed.text
    assert provider.checked_out == [0]
    assert committed_rows(own_schema, "SELECT agent_name FROM proposal_log") == [("TableExtractorAgent",)]
    assert committed_rows(own_schema, "SELECT status FROM proposals") == [("approved",)]
    assert committed_rows(own_schema, "SELECT code, connector FROM feeds") == [("scan_a", "dropzone")]


async def test_no_connection_is_held_during_the_rule_builders_call_or_the_previews_sandbox_run(own_schema, tmp_path,  # noqa: F811
                                                                                                 monkeypatch):
    """Phase 7.38: Build rule calls the RuleBuilderAgent with no connection checked out; Preview affected rows (and a page of
    it) runs the sandbox with none either (read, end the transaction, run, then write)."""
    import apps.api.routers.rule_describe as router
    import core.steps.rule_describe as step
    from tests.test_api_onboarding import Real
    from tests.test_demo_data_scores import generate
    from tests.test_rule_describe import onboarded_to_rules

    provider, runs = WatchingProvider(own_schema), []
    real_draft_rows = step.draft_rows

    def watched(*args, **kwargs):
        runs.append(own_schema.pool.checkedout())
        return real_draft_rows(*args, **kwargs)

    monkeypatch.setattr(step, "draft_rows", watched)
    monkeypatch.setattr(router, "draft_rows", watched)
    folder = generate(tmp_path / "demo")
    async with Real(own_schema, tmp_path, provider=provider).app() as r:
        oid, _ = await onboarded_to_rules(r, folder)
        calls_before = len(provider.checked_out)
        built = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 1000"})
        shown = await r.call("POST", f"/{oid}/rule-specs/{built['proposal_id']}/preview",
                             json={"spec": built["spec"], "size": 8})
        await r.call("GET", f"/{oid}/rule-previews/{shown['preview_id']}/rows", params={"page": 2, "size": 8})
    assert provider.checked_out[calls_before:] == [0]  # the RuleBuilderAgent's one call
    assert set(provider.checked_out) == {0}  # and every agent of the onboarding before it
    assert runs == [0, 0]  # the preview, then its second page
