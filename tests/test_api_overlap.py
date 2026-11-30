"""Phase 7.23, T6: the upload's overlap check and the choice written when the feed is created (apps/api/routers/uploads.py)."""

from __future__ import annotations

import pytest

from ports.config import Settings
from tests.conftest import running_app
from tests.impact_world import world  # noqa: F401
from tests.schedules import SCHEDULE

pytestmark = pytest.mark.anyio

OPERATOR = {"X-Dev-User": "dev-operator"}
REQUESTER = {"X-Dev-User": "dev-requester"}
OCTET = {"Content-Type": "application/octet-stream"}
CSV = b"instr_id,trade_date,traded_qty,note\nsyn-1,2026-11-02,5,a\nsyn-2,2026-11-02,6,b\n"


@pytest.fixture
async def client(world, migrated_engine, tmp_path):  # noqa: F811
    from apps.api.deps import get_blob_store_port
    from apps.api.main import app

    world.session.commit()
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None, dropzone_root=tmp_path / "dz"),
                           session=world.session) as c:
        app.dependency_overrides[get_blob_store_port] = lambda: world.blobs
        yield c


async def upload(client, data: bytes = CSV, name: str = "new_file.csv") -> str:
    response = await client.post(f"/api/amaze/uploads?filename={name}", headers={**OPERATOR, **OCTET}, content=data)
    assert response.status_code == 200, response.text
    return response.json()["upload_id"]


async def overlap(client, upload_id: str, name: str = "new_file.csv", headers=OPERATOR):
    return await client.post(f"/api/amaze/uploads/{upload_id}/overlap", headers=headers, json={"filename": name})


def confirm_body(code: str, **extra) -> dict:
    return {"filename": "new_file.csv", "feed_code": code, "feed_name": code.replace("_", " ").title(), "schedule": SCHEDULE, **extra}


async def test_a_file_whose_columns_a_feed_already_loads_says_so_with_the_share(world, client):
    response = await overlap(client, await upload(client))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "overlap_found" and body["same_file"] == []
    first = body["feeds"][0]
    assert (first["percent"], first["matched_count"], first["column_count"]) == (75, 3, 4)
    assert first["product_code"] in ("syn_loadable", "syn_second")


async def test_the_same_file_uploaded_again_as_a_new_feed_is_flagged_with_the_feed_that_has_it(world, client):
    first = await client.post(f"/api/amaze/uploads/{await upload(client)}/confirm", headers=OPERATOR,
                              json=confirm_body("syn_security_master_copy"))
    assert first.status_code == 200, first.text
    again = (await overlap(client, await upload(client))).json()
    assert [s["feed_code"] for s in again["same_file"]] == ["syn_security_master_copy"]


async def test_a_file_nothing_loads_yet_is_no_overlap(world, client):
    zebra = b"zebra,giraffe\n1,2\n"
    assert (await overlap(client, await upload(client, zebra))).json() == {"outcome": "no_overlap"}


async def test_a_name_that_is_not_a_file_format_is_no_overlap_not_an_error(world, client):
    assert (await overlap(client, await upload(client), name="notes.doc")).json() == {"outcome": "no_overlap"}


async def test_an_unknown_upload_is_404_and_a_requester_is_refused(world, client):
    assert (await overlap(client, "00000000-0000-0000-0000-000000000000")).status_code == 404
    assert (await overlap(client, await upload(client), headers=REQUESTER)).status_code == 403


async def test_continuing_after_the_overlap_is_written_to_the_onboarding_timeline(world, client):
    choice = {"choice": "continue", "feeds": ["syn_loadable"], "percent": 75, "same_file": []}
    done = await client.post(f"/api/amaze/uploads/{await upload(client)}/confirm", headers=OPERATOR,
                             json=confirm_body("syn_after_overlap", overlap=choice))
    assert done.status_code == 200, done.text
    timeline = (await client.get(f"/api/amaze/onboardings/{done.json()['onboarding_id']}/timeline", headers=OPERATOR)).json()
    [entry] = [t for t in timeline if t["title"] == "overlap_choice"]
    assert entry["actor"] == "dev-operator" and entry["detail"] == choice


async def test_a_feed_made_without_any_overlap_has_no_such_event(world, client):
    done = await client.post(f"/api/amaze/uploads/{await upload(client)}/confirm", headers=OPERATOR, json=confirm_body("syn_plain"))
    timeline = (await client.get(f"/api/amaze/onboardings/{done.json()['onboarding_id']}/timeline", headers=OPERATOR)).json()
    assert [t for t in timeline if t["title"] == "overlap_choice"] == []


async def test_a_choice_other_than_continue_is_refused(world, client):
    bad = {"choice": "ignore", "feeds": [], "percent": None, "same_file": []}
    response = await client.post(f"/api/amaze/uploads/{await upload(client)}/confirm", headers=OPERATOR,
                                 json=confirm_body("syn_bad_choice", overlap=bad))
    assert response.status_code == 422
