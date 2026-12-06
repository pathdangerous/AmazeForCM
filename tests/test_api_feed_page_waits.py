"""Phase 7.28b: GET /api/amaze/feeds/{id} says whether a stored file waits to be loaded, through the real upload route and the
drop-folder connector. The answer is read with no database connection held while the folder is listed (the page is built, the
transaction ends, then the folder is read)."""

from __future__ import annotations

import pytest

from core.repositories.source_fetches import SourceFetchRepository
from ports.connectors.dropzone import DropzoneConnector
from tests.test_api_amaze_upload import (  # noqa: F401 (blobs, dropzone and client are fixtures)
    OCTET, OPERATOR, blobs, client, confirmed_feed, csv_bytes, dropzone, files_url,
)

pytestmark = pytest.mark.anyio


async def waiting(client, feed_id) -> bool:
    response = await client.get(f"/api/amaze/feeds/{feed_id}", headers=OPERATOR)
    assert response.status_code == 200, response.text
    return response.json()["stored_file_waiting"]


async def test_a_re_upload_waits_until_the_feed_is_fetched_again(client, db_session):
    feed_id = await confirmed_feed(client)
    assert await waiting(client, feed_id) is False  # the upload's own copy was read by its own first fetch

    stored = await client.post(files_url(feed_id), params={"filename": "Week 2.csv"}, content=csv_bytes(5),
                               headers={**OPERATOR, **OCTET})
    assert stored.status_code == 200, stored.text
    assert await waiting(client, feed_id) is True

    SourceFetchRepository(db_session).record(feed_id=feed_id, outcome="fetched", blob_ref="raw/week2.csv", size_bytes=9)
    db_session.commit()  # what Load now does after it read the newest file
    assert await waiting(client, feed_id) is False


async def test_the_folder_is_listed_with_no_database_transaction_open(client, db_session, monkeypatch):
    feed_id = await confirmed_feed(client)
    real, open_while_listing = DropzoneConnector.stored, []

    def listing(self, source_ref, **kw):  # kw: phase 7.35's pattern
        open_while_listing.append(db_session.in_transaction())
        return real(self, source_ref, **kw)

    monkeypatch.setattr(DropzoneConnector, "stored", listing)
    await waiting(client, feed_id)
    assert open_while_listing == [False]  # listed once, after the page was read and its transaction ended
