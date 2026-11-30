"""Does this data already exist? (phase 7.23, T6; plan docs/plans/phase-7.23.md, assumption 17.)

overlap_of()   before "Create the feed": which existing feeds already load the file's columns, and which feeds have already
               received the very same file (the SHA-256). Read only, no model call; it never blocks anything: the two choices
               on the upload screen are always offered.

A file column counts as already loaded by a feed when the feed has a current mapping whose source column has the same words as
the column (instr_id and Instr ID), or whose glossary element the column names as well as the glossary names it (the score of
core/steps/candidates.py, at the "similar" level or above). An element the glossary has but no feed maps is not loaded data.
The same file: a scheduled load of another feed whose arrival hash is this one, and, when a blob store is given, a feed whose
latest stored file hashes the same (a feed that has not loaded yet).
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.products import ProductRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.repositories.tables import LoadRow
from core.steps.candidates import SIMILAR, score
from core.steps.impact import all_current_mappings
from core.steps.matching import words
from core.steps.result import StepResult
from core.steps.s00_intake import NotATableResult, stored_original, to_canonical
from ports.storage.base import BlobNotFound, BlobStore

FEEDS_SHOWN = 3
STORED_FILES_READ = 100  # feeds whose latest stored file is read for the hash: a bound, not a promise to find every one


class ColumnMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    column: str  # the file's column
    element_key: str
    element_name: str


class FeedOverlap(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed_id: UUID
    feed_code: str
    feed_name: str
    product_code: str | None
    product_name: str | None
    percent: int
    matched_count: int
    column_count: int
    matched: list[ColumnMatch]


class SameFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed_id: UUID
    feed_code: str
    received_at: datetime | None


class OverlapFound(StepResult):
    outcome: Literal["overlap_found"] = "overlap_found"
    feeds: list[FeedOverlap]
    same_file: list[SameFile]


class NoOverlap(StepResult):
    outcome: Literal["no_overlap"] = "no_overlap"


OverlapResult = Annotated[OverlapFound | NoOverlap, Field(discriminator="outcome")]


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_upload_for_overlap(upload_id: UUID, *, filename: str, sheet: str | None, header_row: int | None,
                            blob_store: BlobStore) -> tuple[list[str], str] | None:
    """The columns of the uploaded table and the SHA-256 of the canonical CSV the feed would store: the same bytes a feed made
    from this file keeps, so a file uploaded twice hashes the same. No database. None: the file is no table the overlap can
    read (the screen then says nothing: it never blocks). UploadNotFound if no file is stored under the id."""
    canonical = to_canonical(stored_original(upload_id, blob_store), filename, {"sheet": sheet, "header_row": header_row})
    if isinstance(canonical, NotATableResult):
        return None
    data, _manifest = canonical
    header = next(csv.reader(io.StringIO(data.decode("utf-8-sig"))), [])
    return header, sha256_of(data)


def _same_file(session: Session, sha256: str, blob_store: BlobStore | None) -> list[SameFile]:
    feeds = FeedRepository(session)
    found: dict[UUID, SameFile] = {}
    for feed_id, received_at in session.execute(select(LoadRow.feed_id, LoadRow.received_at).where(LoadRow.content_sha256 == sha256)
                                                .order_by(LoadRow.received_at.desc())):
        found.setdefault(feed_id, SameFile(feed_id=feed_id, feed_code=feeds.get(feed_id).code, received_at=received_at))
    if blob_store is not None:
        fetches = SourceFetchRepository(session)
        for feed in feeds.list()[:STORED_FILES_READ]:
            fetch = None if feed.id in found else fetches.latest_fetched(feed.id)
            if fetch is None or not fetch.blob_ref:
                continue
            try:
                if sha256_of(blob_store.get(fetch.blob_ref)) == sha256:
                    found[feed.id] = SameFile(feed_id=feed.id, feed_code=feed.code, received_at=fetch.created_at)
            except BlobNotFound:
                continue
    return sorted(found.values(), key=lambda s: s.feed_code)


def overlap_of(session: Session, *, columns: Sequence[str], sha256: str | None, blob_store: BlobStore | None = None) -> OverlapResult:
    glossary = GlossaryRepository(session)
    elements = {}
    mapped: dict[UUID, list[tuple[str, str]]] = {}
    for feed_id, source_field, key in all_current_mappings(session):
        mapped.setdefault(feed_id, []).append((source_field, key))
        if key not in elements:
            elements[key] = glossary.get_current(key)
    feeds, products = FeedRepository(session), ProductRepository(session)
    found: list[FeedOverlap] = []
    for feed_id, pairs in mapped.items():
        matches: list[ColumnMatch] = []
        for column in dict.fromkeys(columns):
            same = next((k for f, k in pairs if words(f) == words(column)), None)
            best = max(((score(column, elements[k]), k) for _, k in pairs), default=(0.0, ""))
            key = same or (best[1] if best[0] >= SIMILAR else None)
            if key:
                matches.append(ColumnMatch(column=column, element_key=key, element_name=elements[key].name))
        if matches:
            feed, product = feeds.get(feed_id), products.for_feed(feed_id)
            total = len(set(columns))
            found.append(FeedOverlap(
                feed_id=feed_id, feed_code=feed.code, feed_name=feed.name, product_code=product.code if product else None,
                product_name=product.name if product else None, percent=round(100 * len(matches) / total),
                matched_count=len(matches), column_count=total, matched=matches))
    found.sort(key=lambda f: (-f.percent, f.feed_code))
    same_file = _same_file(session, sha256, blob_store) if sha256 else []
    if not found and not same_file:
        return NoOverlap()
    return OverlapFound(feeds=found[:FEEDS_SHOWN], same_file=same_file)
