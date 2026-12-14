"""Phase 7.41, T5: scripts/report_external_job.py posts one report to the local API with the service key from the environment
(plan docs/plans/phase-7.41.md, assumption 15). The HTTP call is stubbed: no server, no network."""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error

from tests.conftest import REPO_ROOT

_spec = importlib.util.spec_from_file_location("report_external_job", REPO_ROOT / "scripts" / "report_external_job.py")
report_external_job = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report_external_job)


class _Answer(io.BytesIO):
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_script_posts_the_report_with_the_key_and_exits_on_the_answer(monkeypatch, capsys):
    sent = []

    def fake_urlopen(request, timeout):
        sent.append(request)
        return _Answer(json.dumps({"outcome": "run_recorded", "job_code": "UPSTREAM_EOD", "run": {}}).encode())

    monkeypatch.setattr(report_external_job.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("EXTERNAL_JOB_SERVICE_KEY", "test-key-not-a-secret")
    argv = ["--code", "UPSTREAM_EOD", "--date", "2026-12-14", "--outcome", "finished", "--detail", "batch 42",
            "--api", "http://127.0.0.1:8000"]

    assert report_external_job.main(argv) == 0
    (request,) = sent
    assert request.full_url == "http://127.0.0.1:8000/api/external/jobs/UPSTREAM_EOD/runs"
    assert request.get_method() == "POST"
    assert request.get_header("X-amaze-service-key") == "test-key-not-a-secret"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {"business_date": "2026-12-14", "outcome": "finished", "detail": "batch 42"}
    out = capsys.readouterr().out
    assert "run_recorded" in out
    assert "test-key-not-a-secret" not in out  # the key is never printed

    # a refusal (409) prints its outcome and exits 1
    def refused(request, timeout):
        body = json.dumps({"detail": {"outcome": "report_after_finished", "message": "finished is final"}}).encode()
        raise urllib.error.HTTPError(request.full_url, 409, "Conflict", {}, io.BytesIO(body))

    monkeypatch.setattr(report_external_job.urllib.request, "urlopen", refused)
    assert report_external_job.main(argv[:6]) == 1
    assert "report_after_finished" in capsys.readouterr().out

    # no key: exits 2 and calls nothing
    monkeypatch.delenv("EXTERNAL_JOB_SERVICE_KEY")
    monkeypatch.setattr(report_external_job.urllib.request, "urlopen", lambda *a, **k: sent.append("called"))
    assert report_external_job.main(argv[:6]) == 2
    assert sent == [request]
