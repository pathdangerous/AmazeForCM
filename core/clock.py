"""The one clock (phase 7.37d; plan docs/plans/phase-7.37d.md). Times are stored and compared in UTC, so "today" is the UTC
day, never the machine's local date: an IST laptop is a day ahead from 00:00 to 05:30. A business date in a schedule's own
time zone (7.21, 7.32a) is an aware instant converted with .astimezone(zone), and needs no helper here. Tests set the clock by
replacing `now`."""

from __future__ import annotations

from datetime import UTC, date, datetime


def now() -> datetime:
    return datetime.now(UTC)


def utc_today() -> date:
    return now().date()
