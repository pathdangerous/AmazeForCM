"""Phase 7.36e: a limit on wall-clock time is checked only outside the parallel pool (`pytest -q -m serial`), through the
`within` fixture."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
# an upper bound on elapsed time asserted directly (a lower bound, "never before", cannot be broken by a busy machine)
BARE_LIMIT = re.compile(r"^\s*assert (elapsed|time\.(monotonic|perf_counter|time)\(\) - \w+) <", re.MULTILINE)


def test_no_test_asserts_a_time_limit_in_the_parallel_pool():
    bare = [path.name for path in sorted(TESTS.glob("test_*.py")) if BARE_LIMIT.search(path.read_text(encoding="utf-8"))]
    assert bare == []


def test_within_checks_the_limit_when_serial(within, monkeypatch):
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    within(1.0, 2)
    with pytest.raises(AssertionError, match="3.00 s, limit 2 s"):
        within(3.0, 2)


def test_within_leaves_the_limit_to_the_serial_run_in_a_worker(within, monkeypatch):
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    within(3.0, 2)
