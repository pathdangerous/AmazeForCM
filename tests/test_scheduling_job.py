"""Phase 7.36: the configured feed as code plus a scheduling file (docs/plans/phase-7.36.md). No model call, no database.

T1  jobs/<feed_code>.job.json: our own job definition, built by code from the feed's settings.
T2  adf/<feed_code>/pipeline.json and trigger.json, from the job definition; an unknown time zone exports nothing.
T3  the pipeline's sql_parse stage reads only *.sql.
"""

from __future__ import annotations

import json
import uuid
from datetime import time

import pytest

from core.domain.schedule import ScheduleInput
from core.domain.sla import SlaInput, SlaLevel, SlaTableInput
from core.engine.codegen import generate_code
from core.engine.scheduling import AdfExported, AdfTimezoneUnknown, JobSettings, adf_export, job_definition
from tests.test_feed_program import SMALL

def recurring(frequency: str, **kw) -> ScheduleInput:
    return ScheduleInput(kind="recurring", frequency=frequency, expected_time=time(7, 30), grace_minutes=45,
                         timezone=kw.pop("timezone", "Europe/London"), note="call ops@example.com", **kw)


TEAM_A = uuid.UUID("11111111-2222-3333-4444-555555555555")
TEAM_B = uuid.UUID("22222222-3333-4444-5555-666666666666")
IMPACT = "The desk cannot price."
SLA = SlaTableInput.model_validate({"events": [  # phase 7.39: events on teams (was 7.31's late / failed by side)
    {"event": "waiting_for_file", "ladder": [
        {"level": 1, "after": 0, "team_id": str(TEAM_A)},
        {"level": 2, "after": 30, "team_id": str(TEAM_B), "channels": ["in_app", "email"], "impact": IMPACT},
        {"level": 1, "after": 0, "side": "sender", "team_id": str(TEAM_B)}]},
    {"event": "load_failed", "ladder": [{"level": 1, "after": 0, "team_id": str(TEAM_A)}]}],
    "note": "escalate to boss@example.com"})
FULL = JobSettings(schedule=recurring("daily"), dependencies=["syn_bonds", "syn_a"], sla=SLA,
                   file_pattern="BBG security master {dd}-{MM}-{yyyy}.csv")


def code(job: JobSettings | None):
    return generate_code(feed_code="syn_small", feed_name="Small", configuration=SMALL,
                         header=["TICKER", "Close Price", "NOTE"], job=job)


# ---------------------------------------------------------------- T1 the job definition

def test_t1_generate_code_emits_the_job_file():
    files = code(FULL).files
    job = json.loads(files["jobs/syn_small.job.json"])
    assert job["format"] == "amaze.job/1" and job["feed_code"] == "syn_small"
    assert job["program"] == {"duckdb": "pipeline/syn_small.py", "spark": "pipeline/syn_small_spark.py"}
    assert job["input"] == {"file_pattern": "BBG security master {dd}-{MM}-{yyyy}.csv"}
    assert job["on_complete"] == {"step": "report"}


@pytest.mark.parametrize(("schedule", "expected"), [
    (recurring("daily"), {"kind": "recurring", "frequency": "daily", "expected_time": "07:30", "wait_minutes": 45,
                          "timezone": "Europe/London"}),
    (recurring("business_days"), {"kind": "recurring", "frequency": "business_days", "expected_time": "07:30",
                                  "wait_minutes": 45, "timezone": "Europe/London"}),
    (recurring("weekly", weekday=2), {"kind": "recurring", "frequency": "weekly", "weekday": "Wednesday",
                                      "expected_time": "07:30", "wait_minutes": 45, "timezone": "Europe/London"}),
    (recurring("monthly", day_of_month="15"), {"kind": "recurring", "frequency": "monthly", "day_of_month": "15",
                                               "expected_time": "07:30", "wait_minutes": 45, "timezone": "Europe/London"}),
    (recurring("monthly", day_of_month="last"), {"kind": "recurring", "frequency": "monthly", "day_of_month": "last",
                                                 "expected_time": "07:30", "wait_minutes": 45,
                                                 "timezone": "Europe/London"}),
    (ScheduleInput(kind="one_time"), {"kind": "one_time"}),
    (None, None),
])
def test_t1_schedule_per_kind_and_frequency(schedule, expected):
    assert job_definition("syn_small", "Small", JobSettings(schedule=schedule))["schedule"] == expected


def test_t1_dependencies_and_sla_by_side_with_ids_only():
    job = job_definition("syn_small", "Small", FULL)
    assert job["dependencies"] == ["syn_a", "syn_bonds"]
    a, b = str(TEAM_A), str(TEAM_B)
    assert job["sla"] == {"events": [
        {"event": "waiting_for_file", "sla_minutes": None, "ladder": [
            {"level": 1, "after": 0, "side": "receiver", "team_id": a, "channels": ["in_app"], "impact": None},
            {"level": 2, "after": 30, "side": "receiver", "team_id": b, "channels": ["in_app", "email"], "impact": IMPACT},
            {"level": 1, "after": 0, "side": "sender", "team_id": b, "channels": ["in_app"], "impact": None}]},
        {"event": "load_failed", "sla_minutes": None, "ladder": [
            {"level": 1, "after": 0, "side": "receiver", "team_id": a, "channels": ["in_app"], "impact": None}]}]}
    empty = job_definition("syn_small", "Small", JobSettings())
    assert (empty["dependencies"], empty["sla"], empty["input"]) == ([], None, {"file_pattern": None})


def test_t1_byte_identical_and_no_email_or_secret():
    first, second = code(FULL), code(FULL)
    assert first.files == second.files and first.sha256 == second.sha256
    for path, text in first.files.items():
        if path.startswith(("jobs/", "adf/")):
            assert "@example.com" not in text and "ops@" not in text and "boss@" not in text, path
            assert "api_key" not in text.lower() and "password" not in text.lower() and "secret" not in text.lower()


# ---------------------------------------------------------------- T2 the ADF export

def exported(settings: JobSettings) -> dict[str, dict]:
    result = adf_export(job_definition("syn_small", "Small", settings))
    assert isinstance(result, AdfExported) and result.outcome == "adf_exported"
    return {path: json.loads(text) for path, text in result.files.items()}


def test_t2_pipeline_structure():
    pipeline = exported(FULL)["adf/syn_small/pipeline.json"]
    assert pipeline["name"] == "amaze_syn_small"
    props = pipeline["properties"]
    assert props["parameters"] == {"amazeBaseUrl": {"type": "String", "defaultValue": ""},
                                   "feedCode": {"type": "String", "defaultValue": "syn_small"}}
    acts = props["activities"]
    assert [(a["name"], a["type"]) for a in acts] == [
        ("Check dependencies", "WebActivity"), ("Dependencies ready", "IfCondition"),
        ("Run feed program", "DatabricksSparkPython"), ("Report completion", "WebActivity")]
    assert acts[0].get("dependsOn", []) == []
    assert [(a["dependsOn"][0]["activity"], a["dependsOn"][0]["dependencyConditions"]) for a in acts[1:]] == [
        ("Check dependencies", ["Succeeded"]), ("Dependencies ready", ["Succeeded"]), ("Run feed program", ["Completed"])]
    check, ready, run, report = acts
    assert check["typeProperties"]["method"] == "GET"
    assert "/api/amaze/scheduler/feeds/" in check["typeProperties"]["url"]["value"]
    assert "dependencies_ready" in ready["typeProperties"]["expression"]["value"]
    fail = ready["typeProperties"]["ifFalseActivities"][0]
    assert fail["type"] == "Fail" and fail["typeProperties"]["errorCode"] == "waiting_on_dependency"
    assert "output.message" in fail["typeProperties"]["message"]["value"]
    assert run["linkedServiceName"] == {"referenceName": "AmazeDatabricks", "type": "LinkedServiceReference"}
    assert run["typeProperties"]["pythonFile"] == "dbfs:/amaze/pipeline/syn_small_spark.py"
    assert report["typeProperties"]["method"] == "POST" and "/api/amaze/scheduler/runs" in report["typeProperties"]["url"]["value"]
    assert "activity('Run feed program').Status" in report["typeProperties"]["body"]["value"]


@pytest.mark.parametrize(("schedule", "frequency", "extra"), [
    (recurring("daily"), "Day", {}),
    (recurring("business_days"), "Week", {"weekDays": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]}),
    (recurring("weekly", weekday=6), "Week", {"weekDays": ["Sunday"]}),
    (recurring("monthly", day_of_month="15"), "Month", {"monthDays": [15]}),
    (recurring("monthly", day_of_month="last"), "Month", {"monthDays": [-1]}),
])
def test_t2_trigger_recurrence_per_frequency(schedule, frequency, extra):
    trigger = exported(JobSettings(schedule=schedule))["adf/syn_small/trigger.json"]
    assert trigger["name"] == "amaze_syn_small_schedule"
    props = trigger["properties"]
    assert props["type"] == "ScheduleTrigger"
    rec = props["typeProperties"]["recurrence"]
    assert (rec["frequency"], rec["interval"], rec["timeZone"], rec["startTime"]) == (
        frequency, 1, "GMT Standard Time", "2026-01-01T00:00:00")
    assert rec["schedule"] == {"hours": [7], "minutes": [30], **extra}
    assert props["pipelines"] == [{"pipelineReference": {"referenceName": "amaze_syn_small", "type": "PipelineReference"},
                                   "parameters": {"feedCode": "syn_small"}}]


def test_t2_zone_mapping_utc_and_the_refusal():
    rec = exported(JobSettings(schedule=recurring("daily", timezone="UTC")))["adf/syn_small/trigger.json"]
    assert rec["properties"]["typeProperties"]["recurrence"]["timeZone"] == "UTC"
    assert rec["properties"]["typeProperties"]["recurrence"]["startTime"] == "2026-01-01T00:00:00Z"
    ny = exported(JobSettings(schedule=recurring("daily", timezone="America/New_York")))["adf/syn_small/trigger.json"]
    assert ny["properties"]["typeProperties"]["recurrence"]["timeZone"] == "Eastern Standard Time"
    unknown = JobSettings(schedule=recurring("daily", timezone="Pacific/Chatham"))
    refused = adf_export(job_definition("syn_small", "Small", unknown))
    assert isinstance(refused, AdfTimezoneUnknown) and refused.outcome == "adf_timezone_unknown"
    assert refused.timezone == "Pacific/Chatham"
    files = code(unknown).files
    assert "jobs/syn_small.job.json" in files and not [p for p in files if p.startswith("adf/")]
    assert "Pacific/Chatham" in files["README.md"]


def test_t2_one_time_or_no_schedule_has_no_trigger():
    for settings in (JobSettings(schedule=ScheduleInput(kind="one_time", timezone="Pacific/Chatham")), JobSettings()):
        files = exported(settings)
        assert list(files) == ["adf/syn_small/pipeline.json"]
    assert "adf/syn_small/trigger.json" not in code(None).files


def test_t2_byte_identical_on_two_runs():
    one = adf_export(job_definition("syn_small", "Small", FULL))
    two = adf_export(job_definition("syn_small", "Small", FULL))
    assert one.files == two.files and set(code(FULL).files) >= set(one.files)


def test_t1_code_for_feed_reads_the_settings_in_force(db_session, glossary, tmp_path):
    from core.repositories.schedules import FeedScheduleRepository
    from core.repositories.sla import SlaRepository
    from core.steps.codegen import code_for_feed
    from tests.test_onboarding import make_world, run_to

    w = make_world(db_session, tmp_path)
    run_to(w, "go_live")
    feed = w.feed_id
    before = code_for_feed(db_session, feed)
    code_ = next(p for p in before.files if p.startswith("jobs/")).removeprefix("jobs/").removesuffix(".job.json")
    FeedScheduleRepository(db_session).add_version(feed_id=feed, schedule=recurring("weekly", weekday=4), decided_by="dev-x")
    users_only = SlaInput(late=[SlaLevel(level=1, minutes=0, recipients=["dev-operator"]),
                                SlaLevel(level=2, minutes=30, recipients=["dev-exceptions"])])  # a contact must exist
    SlaRepository(db_session).add_version(feed_id=feed, sla=users_only, decided_by="dev-x")
    after = code_for_feed(db_session, feed)
    job = json.loads(after.files[f"jobs/{code_}.job.json"])
    ladder = job["sla"]["events"][0]["ladder"]  # 7.39: converted to waiting_for_file on one-member teams (ids only)
    assert job["schedule"]["weekday"] == "Friday" and [(r["level"], r["after"]) for r in ladder] == [(1, 0), (2, 30)]
    assert after.files[f"adf/{code_}/trigger.json"] != before.files.get(f"adf/{code_}/trigger.json")
    assert after.sha256 != before.sha256  # a changed setting is a changed code version: the pipeline must run again


# ---------------------------------------------------------------- T3 the pipeline's sql_parse is unaffected

def test_t3_sql_parse_reads_only_sql_files():
    from core.steps.pipeline import _sql_parse

    files = dict(code(FULL).files)
    files["jobs/syn_small.job.json"] = "not sql at all {"
    files["adf/syn_small/pipeline.json"] = "not sql either"
    plan = type("Plan", (), {"files": files})()
    ok, log = _sql_parse(plan)
    assert ok, log
    assert not [line for line in log if ".json" in line]
