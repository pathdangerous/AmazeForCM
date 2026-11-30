"""A small world for the phase 7.23 tests: a feed with a released product, a requester who asked for it, a user who was
granted it, and a second feed that maps the same elements. Made the way production makes it (a scheduled load through
steps 12, 13, 15 and 20), so the product, its columns and its requirement are real rows.

    from tests.impact_world import world  # noqa: F401  (a fixture)
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.repositories.grants import ProductGrantRepository
from core.repositories.products import ProductRepository
from core.steps.s20_create_product import FinishContext
from ports.notify.inapp import InAppNotifier
from ports.storage.local import LocalBlobStore
from tests.configured import loadable_feed, onboarding_requirement, volume_csv
from tests.step_chains import run_scheduled

RILEY = "dev-requester"
GRANTEE = "dev-operator"
OWNER = "dev-data-owner"


def deliver(world, feed, content: str | None = None):
    """One scheduled load of `feed` through the whole chain; returns what `run_scheduled` returns."""
    world.n += 1
    key = f"raw/{world.n}/f.csv"
    world.blobs.put(key, (content or volume_csv(10, 0)).encode())
    return run_scheduled(world.session, world.blobs, feed.id, feed.live.id, file_ref=key, context=world.context)


def make_feed(world, code: str) -> SimpleNamespace:
    feed_id, live = loadable_feed(world.session, code=code)
    return SimpleNamespace(id=feed_id, live=live, code=code)


@pytest.fixture
def world(db_session, glossary, tmp_path):
    """`feed` (syn_loadable) released once, so it has a product; Riley asked for it, GRANTEE holds a grant; `second`
    (syn_second) maps the same three elements and has its own released product."""
    context = FinishContext(notifier=InAppNotifier(db_session), threshold=Decimal("90"), operations=["dev-operations"],
                            backend_team=["dev-backend-team"], roles_of=lambda uid: ["requester"],
                            display_name=lambda uid: uid)
    w = SimpleNamespace(session=db_session, blobs=LocalBlobStore(tmp_path / "blob"), context=context, n=0)
    w.feed = make_feed(w, "syn_loadable")
    onboarding_requirement(db_session, w.feed.id, title="Daily volume", elements=["volume"], requester=RILEY)
    assert deliver(w, w.feed).run.load.status == "released"
    w.product = ProductRepository(db_session).for_feed(w.feed.id)
    ProductGrantRepository(db_session).record(product_id=w.product.id, subject_type="user", subject=GRANTEE,
                                              action="grant", decided_by=OWNER)
    w.second = make_feed(w, "syn_second")
    assert deliver(w, w.second).run.load.status == "released"
    w.second_product = ProductRepository(db_session).for_feed(w.second.id)
    return w


@pytest.fixture
async def client(world, migrated_engine):
    """The API on the world's own session (every request shares it and is rolled back with the test)."""
    from ports.config import Settings
    from tests.conftest import running_app

    world.session.commit()
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=world.session) as c:
        yield c
