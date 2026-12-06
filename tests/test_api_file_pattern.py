"""Phase 7.35, T1 and T3 (plan docs/plans/phase-7.35.md): GET and POST /api/amaze/feeds/{id}/file-pattern. Every backend role
reads; the backend team sets; a bad pattern is 422, named. GET also lists the drop folder's files that do not match (T3),
read with no database connection held."""

from __future__ import annotations

import pytest

from core.repositories.feeds import FeedRepository
from ports.config import Settings
from tests.conftest import running_app

pytestmark = pytest.mark.anyio

TEAM = {"X-Dev-User": "dev-backend-team"}
STEWARD = {"X-Dev-User": "dev-data-steward"}
BBG = "BBG security master {dd}-{MM}-{yyyy}.csv"


@pytest.fixture
def drop(tmp_path):
    return tmp_path / "drop"


@pytest.fixture
async def client(db_session, migrated_engine, drop):
    settings = Settings(_env_file=None, dropzone_root=drop)
    async with running_app(engine=migrated_engine, settings=settings, session=db_session) as c:
        yield c


@pytest.fixture
def feed(db_session):
    made = FeedRepository(db_session).create_candidate(code="syn_api_pattern", name="Api pattern", source_code="syn_api_pattern",
                                                       connector="dropzone", source_ref="dropzone/syn_api_pattern")
    db_session.commit()  # a GET ends its read with a rollback; the feed must outlive it
    return made.id


async def test_the_backend_team_saves_and_every_backend_role_reads(client, feed):
    url = f"/api/amaze/feeds/{feed}/file-pattern"
    empty = (await client.get(url, headers=STEWARD)).json()
    assert (empty["outcome"], empty["current"], empty["not_matching"]) == ("file_pattern_shown", None, [])
    assert (await client.post(url, json={"pattern": BBG}, headers=STEWARD)).status_code == 403
    saved = await client.post(url, json={"pattern": BBG}, headers=TEAM)
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "file_pattern_saved" and saved.json()["version"]["version"] == 1
    shown = (await client.get(url, headers=STEWARD)).json()
    assert shown["current"]["pattern"] == BBG


@pytest.mark.parametrize(("pattern", "words"), [("BBG.csv", "{yyyy}"), ("{yyyy}{MM}{dd}{dd}.csv", "twice"),
                                                ("{yyyy}{MM}{dd}{HH}.csv", "{HH}")])
async def test_a_bad_pattern_is_422_in_words(client, feed, pattern, words):
    refused = await client.post(f"/api/amaze/feeds/{feed}/file-pattern", json={"pattern": pattern}, headers=TEAM)
    assert refused.status_code == 422 and words in refused.json()["detail"]


async def test_the_files_that_do_not_match_are_listed(client, feed, drop):
    folder = drop / "syn_api_pattern"
    folder.mkdir(parents=True)
    for name in ("BBG security master 02-12-2026.csv", "notes.txt", "BBG security master 30-02-2026.csv", "readme.csv",
                 ".hidden", "late.csv.part"):
        (folder / name).write_bytes(b"a\n1\n")
    url = f"/api/amaze/feeds/{feed}/file-pattern"
    assert (await client.get(url, headers=TEAM)).json()["not_matching"] == []  # no pattern: nothing is ignored
    assert (await client.post(url, json={"pattern": BBG}, headers=TEAM)).status_code == 200
    shown = (await client.get(url, headers=STEWARD)).json()
    assert shown["not_matching"] == ["BBG security master 30-02-2026.csv", "notes.txt", "readme.csv"]
