"""Phase 7.36e: Approve & next at Profile and the feed page's sign-off take their locks in one order (source, feed row,
...). Both at once on one feed end in one 200 and one named 409, never a deadlock."""

from __future__ import annotations

import asyncio
import threading

import pytest

from core.repositories.feeds import FeedRepository
from tests.test_api_onboarding import BASE, DEMO, OP, real, upload_and_confirm  # noqa: F401 (real is a fixture)
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)

pytestmark = pytest.mark.anyio

ROUNDS = 20


class FirstLock:
    """After its first lock, each request thread waits a moment for the other to hold its own first lock. With two lock
    orders both then hold one and want the other: a deadlock, every time. With one order the second cannot get its first
    lock, so the first waits in vain and goes on."""

    def __init__(self) -> None:
        self.new_round()

    def new_round(self) -> None:
        self.barrier, self.seen = threading.Barrier(2), set()

    def after(self, take):
        def locking(*args, **kwargs):
            out = take(*args, **kwargs)
            me = threading.get_ident()
            if me not in self.seen:
                self.seen.add(me)
                try:
                    self.barrier.wait(0.5)
                except threading.BrokenBarrierError:
                    pass
            return out

        return locking


async def test_approve_and_next_and_a_page_sign_off_at_once_never_deadlock(real, monkeypatch):  # noqa: F811
    import core.steps.onboarding as onboarding
    import core.steps.s03_signoff as s03

    first = FirstLock()
    winners = []
    async with real.app() as r:
        for module in (onboarding, s03):
            monkeypatch.setattr(module, "lock_source", first.after(module.lock_source))
        monkeypatch.setattr(FeedRepository, "lock", first.after(FeedRepository.lock))
        for i in range(ROUNDS):
            code = f"syn_lock_{i:02d}"
            confirmed = await upload_and_confirm(r.client, feed_code=code, feed_name=code)
            oid, feed_id = confirmed["onboarding_id"], confirmed["feed_id"]
            r.worker.drain()
            first.new_round()

            def approve():
                return r.client.post(f"{BASE}/{oid}/approve", headers=OP, json={})

            def sign():
                return r.client.post(f"/api/amaze/feeds/{feed_id}/signoff", headers=OP,
                                     json={"outcome": "rejected", "gaps": [], "reasons": ["Not licensed."]})

            async def later(send):
                await asyncio.sleep(0.1)
                return await send()

            if i % 2:
                signed, approved = await asyncio.gather(sign(), later(approve))
            else:
                approved, signed = await asyncio.gather(approve(), later(sign))

            statuses = (approved.status_code, signed.status_code)
            assert sorted(statuses) == [200, 409], (i, approved.text, signed.text)
            stage = committed(r.engine, "SELECT stage FROM feeds WHERE code = :c", c=code)
            if approved.status_code == 200:
                winners.append("onboarding")
                assert "only a candidate feed" in signed.json()["detail"], signed.text
                assert stage == [("registered",)]
            else:
                winners.append("page")
                assert approved.json()["detail"] == "onboarding_rejected: Rejected: Not licensed.", approved.text
                assert stage == [("rejected",)]
    assert len(winners) == ROUNDS and set(winners) == {"onboarding", "page"}, winners
