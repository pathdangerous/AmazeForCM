"""Phase 7.41, T5: report one run of an external job to Amaze, as the job itself would (plan docs/plans/phase-7.41.md,
assumption 15). The demo uses it to show a job calling in.

    python scripts/report_external_job.py --code UPSTREAM_EOD --date 2026-12-14 --outcome finished [--detail TEXT]
                                          [--api http://127.0.0.1:8000]

Posts {business_date, outcome, detail} to POST /api/external/jobs/{code}/runs with the header X-Amaze-Service-Key, the key
read from the environment variable EXTERNAL_JOB_SERVICE_KEY (never printed). Standard library only. Prints the answer's
outcome (and a refusal's message). Exit 0 on 200/201, 1 on any other answer or no answer, 2 when the key is not set.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

KEY_ENV = "EXTERNAL_JOB_SERVICE_KEY"
DEFAULT_API = "http://127.0.0.1:8000"
TIMEOUT_S = 30


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Report one run of an external job to Amaze.")
    p.add_argument("--code", required=True, help="the job's code, e.g. UPSTREAM_EOD")
    p.add_argument("--date", required=True, type=date.fromisoformat, help="the business date, YYYY-MM-DD")
    p.add_argument("--outcome", required=True, choices=["finished", "failed"])
    p.add_argument("--detail", default=None, help="optional words about the run")
    p.add_argument("--api", default=DEFAULT_API, help=f"the Amaze API (default {DEFAULT_API})")
    return p.parse_args(argv)


def _outcome(body: bytes) -> tuple[str, str | None]:
    """The answer's outcome and message: {"outcome": ...} or a refusal's {"detail": {"outcome", "message"}}."""
    try:
        answer = json.loads(body or b"{}")
    except ValueError:
        return "unreadable_answer", None
    detail = answer.get("detail") if isinstance(answer, dict) else None
    if isinstance(detail, dict):
        return str(detail.get("outcome", "refused")), detail.get("message")
    if isinstance(answer, dict) and "outcome" in answer:
        return str(answer["outcome"]), None
    return "refused", json.dumps(detail) if detail is not None else None


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    key = os.environ.get(KEY_ENV, "")
    if not key.strip():
        print(f"service_key_not_set: set {KEY_ENV} in the environment first", file=sys.stderr)
        return 2
    url = f"{args.api.rstrip('/')}/api/external/jobs/{urllib.parse.quote(args.code, safe='')}/runs"
    body = {"business_date": args.date.isoformat(), "outcome": args.outcome}
    if args.detail is not None:
        body["detail"] = args.detail
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Amaze-Service-Key": key})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as err:
        with err:  # a refusal's body is read, then closed
            status, raw = err.code, err.read()
    except urllib.error.URLError as err:
        print(f"no_answer: {args.api} did not answer ({err.reason})")
        return 1
    outcome, message = _outcome(raw)
    print(f"{status} {outcome}" + (f": {message}" if message else ""))
    return 0 if status in (200, 201) else 1


if __name__ == "__main__":
    sys.exit(main())
