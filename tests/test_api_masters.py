"""Phase 7.37a, T4: GET /api/amaze/masters/securities and /securities/{internal_id}. Read only; every backend role reads; the
requester gets 403; an unknown internal ID is 404."""

from __future__ import annotations

import pytest

from tests.conftest import running_app
from tests.test_mastering import files, master, source  # noqa: F401 (fixtures)

pytestmark = pytest.mark.anyio

STEWARD, OPERATOR, REQUESTER = ({"X-Dev-User": u} for u in ("dev-data-steward", "dev-operator", "dev-requester"))


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session) as c:
        yield c


async def test_every_backend_role_reads_the_list_and_a_detail(client, db_session, source, files):  # noqa: F811
    master(db_session, source, files["v1"][:3])
    db_session.commit()  # a GET ends its read with a rollback; the master must outlive it
    for who in (STEWARD, OPERATOR):
        listed = await client.get("/api/amaze/masters/securities", headers=who)
        assert listed.status_code == 200, listed.text
        assert listed.json()["outcome"] == "securities_listed" and listed.json()["total"] == 3
    one = listed.json()["securities"][0]["internal_id"]
    found = await client.get("/api/amaze/masters/securities", params={"q": one.lower()}, headers=STEWARD)
    assert [s["internal_id"] for s in found.json()["securities"]] == [one]
    shown = await client.get(f"/api/amaze/masters/securities/{one}", headers=STEWARD)
    assert shown.status_code == 200 and shown.json()["outcome"] == "security_shown"
    assert [s["section"] for s in shown.json()["sections"]] == ["A", "B", "C", "D", "E", "J"]


async def test_the_requester_is_refused_and_an_unknown_id_is_404(client):
    assert (await client.get("/api/amaze/masters/securities", headers=REQUESTER)).status_code == 403
    assert (await client.get("/api/amaze/masters/securities/AMZ999999", headers=STEWARD)).status_code == 404
