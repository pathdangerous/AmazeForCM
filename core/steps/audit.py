"""The monthly audit view (phase 7.15, T4; plan docs/plans/phase-7.15.md, 2.4). Read only.

One row per decision of the month (an approvals row: who, role, decision, note) with its item, its feed, who made the item
(an agent; a person; rules) and, for a decision by `system`, system; the code version of the feed in force at that moment
(the latest code_versions row at or before the decision); whether it is a waiver. And one row per rerun of a held load: who
started it (None before 0035 recorded it), why, the load it reruns, the code version its go-live pinned. And, from phase 7.16,
one row per erase of profiling history (who, why, the versions erased). Filters: feed and
person. The CSV is the same rows; a cell that starts like a formula (= + - @) is prefixed with a quote so a spreadsheet
never runs it. Months are UTC calendar months.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, date, datetime, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.domain.schedule import ScheduleInput

MONTH = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")
CSV_COLUMNS = ("time", "kind", "feed", "who", "role", "decision", "item", "summary", "by", "agent", "code_version", "waiver",
               "rerun_of", "note")
SUMMARY_KEYS = ("summary", "reason", "source_field", "rule_key", "column")


class AuditRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    at: datetime
    kind: Literal["decision", "rerun", "erasure", "upload", "schedule", "defect", "query"]
    feed_id: UUID | None
    feed_code: str | None
    who: str | None  # None: a rerun made before 0035 recorded who
    role: str | None
    decision: Literal["approved", "rejected", "started", "erased", "uploaded", "set", "changed",
                      "raised", "assigned", "moved", "severity", "reopened",  # the five: a defect's events (7.25)
                      "downloaded"]  # a consumer's CSV or Excel file (7.27)
    item: str  # the proposal's kind, "load" for a rerun, "profiles" for an erase (7.16), "glossary_upload" (7.19), "schedule" (7.21), "defect" (7.25)
    summary: str
    by: Literal["agent", "manual", "rule", "system"]  # who made the item; `system` when system decided
    agent: str | None
    code_version: int | None
    waiver: bool
    rerun_of: UUID | None
    note: str | None
    proposal_id: UUID | None = None
    load_id: UUID | None = None
    upload_id: UUID | None = None


DECISIONS = text("""
SELECT a.created_at AS at, a.decided_by, a.role, a.decision, a.note, p.id AS proposal_id, p.kind, p.payload, p.origin,
       p.feed_id, f.code AS feed_code, pl.agent_name,
       (SELECT c.version FROM code_versions c WHERE c.feed_id = p.feed_id AND c.created_at <= a.created_at
         ORDER BY c.version DESC LIMIT 1) AS code_version
  FROM approvals a JOIN proposals p ON p.id = a.proposal_id
  LEFT JOIN feeds f ON f.id = p.feed_id LEFT JOIN proposal_log pl ON pl.id = p.proposal_log_id
 WHERE a.created_at >= :start AND a.created_at < :end
   AND (CAST(:feed AS uuid) IS NULL OR p.feed_id = CAST(:feed AS uuid))
   AND (CAST(:person AS text) IS NULL OR a.decided_by = CAST(:person AS text))
 ORDER BY a.created_at, p.created_at, a.step, a.id
""")

RERUNS = text("""
SELECT l.received_at AS at, l.id AS load_id, l.feed_id, f.code AS feed_code, l.rerun_by, l.rerun_reason, l.rerun_of_load_id,
       (SELECT c.version FROM feed_go_lives g JOIN code_versions c ON c.id = g.code_version_id WHERE g.id = l.go_live_id)
         AS code_version
  FROM loads l JOIN feeds f ON f.id = l.feed_id
 WHERE l.rerun_of_load_id IS NOT NULL AND l.received_at >= :start AND l.received_at < :end
   AND (CAST(:feed AS uuid) IS NULL OR l.feed_id = CAST(:feed AS uuid))
   AND (CAST(:person AS text) IS NULL OR l.rerun_by = CAST(:person AS text))
 ORDER BY l.received_at, l.id
""")


ERASURES = text("""
SELECT e.at, e.feed_id, e.feed_code, e."by", e.reason, e.erased_versions,
       (SELECT c.version FROM code_versions c WHERE c.feed_id = e.feed_id AND c.created_at <= e.at
         ORDER BY c.version DESC LIMIT 1) AS code_version
  FROM profile_erasures e
 WHERE e.at >= :start AND e.at < :end
   AND (CAST(:feed AS uuid) IS NULL OR e.feed_id = CAST(:feed AS uuid))
   AND (CAST(:person AS text) IS NULL OR e."by" = CAST(:person AS text))
 ORDER BY e.at, e.id
""")


UPLOADS = text("""
SELECT u.id, u.created_at AS at, u.uploaded_by, u.file_name, u.counts
  FROM glossary_uploads u
 WHERE u.created_at >= :start AND u.created_at < :end
   AND CAST(:feed AS uuid) IS NULL  -- an upload has no feed, so a feed filter hides it
   AND (CAST(:person AS text) IS NULL OR u.uploaded_by = CAST(:person AS text))
 ORDER BY u.created_at, u.id
""")
SCHEDULES = text("""
SELECT s.created_at AS at, s.feed_id, f.code AS feed_code, s.decided_by, s.version, s.kind, s.frequency, s.weekday,
       s.day_of_month, s.expected_time, s.grace_minutes, s.timezone, s.notify_owner, s.note,
       (SELECT c.version FROM code_versions c WHERE c.feed_id = s.feed_id AND c.created_at <= s.created_at
         ORDER BY c.version DESC LIMIT 1) AS code_version
  FROM feed_schedules s JOIN feeds f ON f.id = s.feed_id
 WHERE s.created_at >= :start AND s.created_at < :end
   AND (CAST(:feed AS uuid) IS NULL OR s.feed_id = CAST(:feed AS uuid))
   AND (CAST(:person AS text) IS NULL OR s.decided_by = CAST(:person AS text))
 ORDER BY s.created_at, s.id
""")
DEFECT_EVENTS = text("""
SELECT e.created_at AS at, e.event, e.from_value, e.to_value, e.actor, e.note, d.number, d.title, d.feed_id, d.feed_code,
       (SELECT c.version FROM code_versions c WHERE c.feed_id = d.feed_id AND c.created_at <= e.created_at
         ORDER BY c.version DESC LIMIT 1) AS code_version, rd.number AS related_number
  FROM defect_events e JOIN defects d ON d.id = e.defect_id LEFT JOIN defects rd ON rd.id = e.related_defect_id
 WHERE e.event IN ('raised', 'assigned', 'status', 'severity', 'reopened') AND e.created_at >= :start AND e.created_at < :end
   AND (CAST(:feed AS uuid) IS NULL OR d.feed_id = CAST(:feed AS uuid))
   AND (CAST(:person AS text) IS NULL OR e.actor = CAST(:person AS text))
 ORDER BY e.created_at, e.seq
""")
QUERIES = text("""
SELECT r.created_at AS at, r.user_id, r.kind, r.product_code, r.rows_returned, r.spec_hash, r.load_id, r.api_key_id, f.id AS feed_id,
       f.code AS feed_code,
       (SELECT c.version FROM code_versions c WHERE c.feed_id = f.id AND c.created_at <= r.created_at
         ORDER BY c.version DESC LIMIT 1) AS code_version
  FROM query_runs r LEFT JOIN products p ON p.code = r.product_code LEFT JOIN feeds f ON f.id = p.feed_id
 WHERE r.kind <> 'view' AND r.created_at >= :start AND r.created_at < :end
   AND (CAST(:feed AS uuid) IS NULL OR p.feed_id = CAST(:feed AS uuid))
   AND (CAST(:person AS text) IS NULL OR r.user_id = CAST(:person AS text))
 ORDER BY r.created_at, r.id
""")
DEFECT_DECISION = {"raised": "raised", "assigned": "assigned", "status": "moved", "severity": "severity", "reopened": "reopened"}
COUNT_ORDER = ("new", "update", "unchanged", "invalid", "alias_conflict", "duplicate_in_file")


def _defect_summary(r) -> str:
    """What one defect event says, in words (phase 7.25): a comment and a linked occurrence are not decisions and are not rows."""
    if r.event == "raised":
        return f"{r.number}: {r.title}"
    if r.event == "assigned":
        return f"{r.number} assigned to {r.to_value}"
    if r.event == "status":
        return f"{r.number} moved from {r.from_value} to {r.to_value}" + (f" (a duplicate of {r.related_number})" if r.related_number else "")
    if r.event == "severity":
        return f"{r.number} severity {r.from_value} to {r.to_value}"
    return f"{r.number} reopened (it was {r.from_value})"


def month_bounds(month: str) -> tuple[datetime, datetime]:
    """ValueError for anything but YYYY-MM."""
    found = MONTH.fullmatch(month)
    if found is None:
        raise ValueError(f"A month is written YYYY-MM, not {month!r}")
    year, number = int(found[1]), int(found[2])
    first, after = date(year, number, 1), date(year + (number == 12), number % 12 + 1, 1)
    return datetime.combine(first, time.min, tzinfo=UTC), datetime.combine(after, time.min, tzinfo=UTC)


def _summary(kind: str, payload: dict) -> str:
    return next((payload[k] for k in SUMMARY_KEYS if isinstance(payload.get(k), str) and payload[k]), kind.replace("_", " "))


def audit_rows(session: Session, *, month: str, feed_id: UUID | None = None, person: str | None = None) -> list[AuditRow]:
    """Read only. ValueError (a bad month). Time order; ties by proposal and step."""
    start, end = month_bounds(month)
    params = {"start": start, "end": end, "feed": feed_id, "person": person}
    rows: list[AuditRow] = []
    for r in session.execute(DECISIONS, params):
        waiver = r.kind == "exception_fix" and r.payload.get("action") == "waive"
        rows.append(AuditRow(
            at=r.at, kind="decision", feed_id=r.feed_id, feed_code=r.feed_code, who=r.decided_by, role=r.role,
            decision=r.decision, item=r.kind, summary=_summary(r.kind, r.payload),
            by="system" if r.decided_by == "system" else ("agent" if r.origin == "agent" else r.origin),
            agent=r.agent_name, code_version=r.code_version, waiver=waiver, rerun_of=None, note=r.note,
            proposal_id=r.proposal_id))
    for r in session.execute(RERUNS, params):
        rows.append(AuditRow(
            at=r.at, kind="rerun", feed_id=r.feed_id, feed_code=r.feed_code, who=r.rerun_by, role=None, decision="started",
            item="load", summary="Rerun of a held load's file", by="manual", agent=None, code_version=r.code_version,
            waiver=False, rerun_of=r.rerun_of_load_id, note=r.rerun_reason, load_id=r.load_id))
    for r in session.execute(ERASURES, params):  # phase 7.16: an erase of profiling history is a decision too
        rows.append(AuditRow(
            at=r.at, kind="erasure", feed_id=r.feed_id, feed_code=r.feed_code, who=r.by, role=None, decision="erased",
            item="profiles", summary="Erased profile versions " + ", ".join(map(str, r.erased_versions)), by="manual",
            agent=None, code_version=r.code_version, waiver=False, rerun_of=None, note=r.reason))
    for r in session.execute(UPLOADS, params):  # phase 7.19: a glossary upload, then each decision on its rows (above)
        counts = ", ".join(f"{r.counts[c]} {c.replace('_', ' ')}" for c in COUNT_ORDER if c in r.counts)
        rows.append(AuditRow(
            at=r.at, kind="upload", feed_id=None, feed_code=None, who=r.uploaded_by, role=None, decision="uploaded",
            item="glossary_upload", summary=f"{r.file_name}: {counts}", by="manual", agent=None, code_version=None,
            waiver=False, rerun_of=None, note=None, upload_id=r.id))
    for r in session.execute(SCHEDULES, params):  # phase 7.21: when a feed is expected is set and changed by a person
        described = ScheduleInput(kind=r.kind, frequency=r.frequency, weekday=r.weekday, day_of_month=r.day_of_month,
                                  expected_time=r.expected_time, grace_minutes=r.grace_minutes, timezone=r.timezone).describe()
        rows.append(AuditRow(
            at=r.at, kind="schedule", feed_id=r.feed_id, feed_code=r.feed_code, who=r.decided_by, role=None,
            decision="set" if r.version == 1 else "changed", item="schedule", summary=f"{described} (version {r.version})",
            by="manual", agent=None, code_version=r.code_version, waiver=False, rerun_of=None, note=r.note))
    for r in session.execute(DEFECT_EVENTS, params):  # phase 7.25: who raised, assigned, moved, rated and reopened a defect
        rows.append(AuditRow(
            at=r.at, kind="defect", feed_id=r.feed_id, feed_code=r.feed_code, who=r.actor, role=None,
            decision=DEFECT_DECISION[r.event], item="defect", summary=_defect_summary(r), by="manual", agent=None,
            code_version=r.code_version, waiver=False, rerun_of=None, note=r.note))
    for r in session.execute(QUERIES, params):  # phase 7.27: a download is data leaving Amaze; a view is not a row (it is counted)
        rows.append(AuditRow(
            at=r.at, kind="query", feed_id=r.feed_id, feed_code=r.feed_code, who=r.user_id, role=None, decision="downloaded",
            item="query", summary=f"{r.product_code}: {r.rows_returned} rows as {r.kind}, spec {r.spec_hash[:8]}, release "
                                  f"{str(r.load_id)[:8]}" + (f", API key {r.api_key_id}" if r.api_key_id else ""), by="manual", agent=None, code_version=r.code_version, waiver=False,
            rerun_of=None, note=None, load_id=r.load_id))
    return sorted(rows, key=lambda row: row.at)  # stable: decisions keep their query order within a time


def _safe(value: object) -> str:
    cell = "" if value is None else str(value)
    return "'" + cell if cell[:1] in ("=", "+", "-", "@", "\t", "\r") else cell


def audit_csv(rows: list[AuditRow]) -> str:
    """RFC 4180, UTF-8 text, one header row. A cell that starts like a formula is quoted with a leading apostrophe."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for r in rows:
        writer.writerow([_safe(v) for v in (
            r.at.astimezone(UTC).isoformat(), r.kind, r.feed_code, r.who if r.who is not None else "not recorded", r.role,
            r.decision, r.item, r.summary, r.by, r.agent, r.code_version, "yes" if r.waiver else "no", r.rerun_of, r.note)])
    return out.getvalue()
