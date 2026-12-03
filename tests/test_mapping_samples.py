"""Phase 7.30, T3: two random sample records on a mapping (docs/plans/phase-7.30.md). Read only, no model call.

The rows are drawn from the feed's latest fetched file with the random.Random the caller passes; the answer is a typed
result: samples_shown, no_file, column_not_found.
"""

from __future__ import annotations

from random import Random
from uuid import uuid4

import pytest

from core.steps.mapping_samples import ColumnNotFound, NoFile, SamplesShown, draw_samples, mapping_samples_plan
from tests.conftest import running_app
from tests.configured import mapping_proposal, volume_csv
from tests.test_rule_rows import HEADERS, fetch, world  # noqa: F401 (world is a fixture)

pytestmark = pytest.mark.anyio


def draw(world, column="traded_qty", n=2, seed=7):  # noqa: F811
    plan = mapping_samples_plan(world.session, world.feed_id)
    world.session.commit()
    return draw_samples(plan, column=column, n=n, blob_store=world.blobs, rng=Random(seed))


def test_a_seeded_draw_returns_those_rows_with_their_numbers_and_the_other_mapped_columns(world):  # noqa: F811
    fetch(world, volume_csv(rows=10, flagged=0))
    shown = draw(world)
    assert isinstance(shown, SamplesShown) and (shown.column, shown.row_count) == ("traded_qty", 10)
    expected = sorted(Random(7).sample(range(1, 11), 2))
    assert [s.row for s in shown.samples] == expected and expected != [1, 2]
    first = shown.samples[0]
    assert first.value == "1000"
    assert [(o.column, o.value) for o in first.others] == [("instr_id", f"syn-{first.row:04d}"),
                                                           ("trade_date", "2026-11-02")]


def test_a_pending_mapping_is_among_the_other_columns_and_an_unmapped_column_is_not(world):  # noqa: F811
    fetch(world, "instr_id,trade_date,traded_qty,venue,note\nsyn-1,2026-11-02,5,XLON,x\n")
    mapping_proposal(world.session, world.feed_id, "venue", ["exchange_mic"])
    [row] = draw(world).samples
    assert [o.column for o in row.others] == ["instr_id", "trade_date", "venue"]


def test_asking_for_more_rows_than_the_file_has_returns_every_row(world):  # noqa: F811
    fetch(world, volume_csv(rows=3, flagged=0))
    assert [s.row for s in draw(world, n=50).samples] == [1, 2, 3]


def test_a_feed_with_no_fetched_file_is_no_file(world):  # noqa: F811
    assert isinstance(draw(world), NoFile)


def test_a_column_the_file_does_not_have_is_column_not_found(world):  # noqa: F811
    fetch(world, volume_csv(rows=3, flagged=0))
    assert isinstance(draw(world, column="no_such_column"), ColumnNotFound)


async def test_the_endpoint_answers_the_typed_result(world, migrated_engine):  # noqa: F811
    from apps.api.deps import get_blob_store_port
    from apps.api.main import app

    fetch(world, volume_csv(rows=5, flagged=0))
    world.session.commit()
    async with running_app(engine=migrated_engine, session=world.session) as client:
        app.dependency_overrides[get_blob_store_port] = lambda: world.blobs
        url = f"/api/amaze/feeds/{world.feed_id}/mapping-samples"
        got = await client.get(url, params={"column": "traded_qty"}, headers=HEADERS)
        assert got.status_code == 200 and got.json()["outcome"] == "samples_shown" and len(got.json()["samples"]) == 2
        missing = await client.get(url, params={"column": "nope"}, headers=HEADERS)
        assert missing.status_code == 200 and missing.json()["outcome"] == "column_not_found"
        assert (await client.get(url, params={"column": "traded_qty"},
                                 headers={"X-Dev-User": "dev-requester"})).status_code == 403
        unknown = await client.get(f"/api/amaze/feeds/{uuid4()}/mapping-samples", params={"column": "x"}, headers=HEADERS)
        assert unknown.status_code == 404
