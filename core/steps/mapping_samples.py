"""Two random sample records on a mapping (phase 7.30, T3, plan docs/plans/phase-7.30.md). Read only: no model call.

The pattern of rule_rows.draft_rows(): mapping_samples_plan() reads what is needed, the caller ends the transaction,
draw_samples() reads the feed's latest fetched file through BlobStore.get() and DuckDB in memory, with no session. The
values go to the person who asked and nowhere else: no agent input is built here. Outcomes (rule 3): samples_shown,
no_file, column_not_found.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.engine.sandbox import FileUnreadable, Sandbox
from core.repositories.configuration import MappingRepository
from core.repositories.feeds import FeedRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.steps.result import StepResult
from ports.storage.base import BlobNotFound, BlobStore


class ColumnValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    column: str
    value: str | None


class SampleRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    row: int  # the data row's number from 1, in file order
    value: str | None  # the asked column's raw value
    others: list[ColumnValue]  # the same row's other mapped columns


class SamplesShown(StepResult):
    outcome: Literal["samples_shown"] = "samples_shown"
    column: str
    row_count: int
    samples: list[SampleRecord]


class NoFile(StepResult):
    outcome: Literal["no_file"] = "no_file"
    reason: str


class ColumnNotFound(StepResult):
    outcome: Literal["column_not_found"] = "column_not_found"
    column: str


MappingSamplesResult = Annotated[SamplesShown | NoFile | ColumnNotFound, Field(discriminator="outcome")]


@dataclass(frozen=True)
class SamplesPlan:
    file_ref: str | None
    mapped: frozenset[str]  # source columns with a current or pending mapping, in lower case


def mapping_samples_plan(session: Session, feed_id: UUID) -> SamplesPlan:
    """Read only. FeedNotFound for an unknown feed. During an onboarding nothing is approved yet, so a column with a
    pending mapping proposal (not one that leaves it out) counts as mapped."""
    FeedRepository(session).get(feed_id)
    mapped = {m.source_field for m in MappingRepository(session).current_for_feed(feed_id)}
    mapped |= {p.payload["source_field"] for p in ProposalRepository(session).list_for_feed(feed_id, "mapping", "pending")
               if not p.payload.get("excluded")}
    fetch = SourceFetchRepository(session).latest_fetched(feed_id)
    return SamplesPlan(file_ref=fetch.blob_ref if fetch else None, mapped=frozenset(c.lower() for c in mapped))


def draw_samples(plan: SamplesPlan, *, column: str, n: int, blob_store: BlobStore,
                 rng: Random) -> SamplesShown | NoFile | ColumnNotFound:
    """No session. `n` rows drawn without repeats (every row when the file has fewer), shown in file order."""
    if plan.file_ref is None:
        return NoFile(reason="The feed has no fetched file yet.")
    try:
        content = blob_store.get(plan.file_ref)
    except BlobNotFound:
        return NoFile(reason="The feed's latest file is no longer stored.")
    box = Sandbox(timeout_seconds=0)
    try:
        with tempfile.TemporaryDirectory(prefix="amaze-samples-") as folder:
            path = Path(folder) / "file.csv"
            path.write_bytes(content)
            try:
                box.load_csv(path)
            except FileUnreadable as exc:
                return NoFile(reason=f"DuckDB could not read the file: {exc}")
        header = [r[0] for r in box.execute("DESCRIBE raw") if r[0] != "_row"]
        asked = next((name for name in header if name.lower() == column.lower()), None)
        if asked is None:
            return ColumnNotFound(column=column)
        total = box.execute("SELECT count(*) FROM raw")[0][0]
        if total == 0:
            return NoFile(reason="The file has no data rows.")
        numbers = sorted(rng.sample(range(1, total + 1), min(n, total)))
        shown = [asked] + [name for name in header if name != asked and name.lower() in plan.mapped]
        # The numbers are integers this function made; the names are the file's own header, quoted.
        picked = ", ".join('"' + name.replace('"', '""') + '"' for name in shown)
        rows = box.execute(f"SELECT _row, {picked} FROM raw WHERE _row IN ({', '.join(map(str, numbers))}) ORDER BY _row")
    finally:
        box.close()
    samples = [SampleRecord(row=int(r[0]), value=r[1],
                            others=[ColumnValue(column=name, value=v) for name, v in zip(shown[1:], r[2:], strict=True)])
               for r in rows]
    return SamplesShown(column=asked, row_count=total, samples=samples)
