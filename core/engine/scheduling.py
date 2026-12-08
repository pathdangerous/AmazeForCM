"""The feed's job definition and its Azure Data Factory export (phase 7.36). Code only: no model, no database, no clock.

job_definition()  jobs/<feed_code>.job.json, our own source of truth: the schedule, the load dependencies, the SLA ladders
                  by side (recipients by id, never an email; free-text notes left out), the file-name pattern, the program
                  and the completion step
adf_export()      from the job definition, adf/<feed_code>/pipeline.json and (a recurring feed only) trigger.json; a time zone
                  with no ADF name is adf_timezone_unknown and nothing is exported
Same input, byte-identical output (fixed key order, sorted lists, a fixed trigger start).
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict

from core.domain.schedule import WEEKDAYS, ScheduleInput
from core.domain.sla import SlaTableInput

JOB_FORMAT = "amaze.job/1"
DATABRICKS_LINKED_SERVICE = "AmazeDatabricks"
TRIGGER_START = "2026-01-01T00:00:00"  # fixed, so the export is byte-identical; ADF runs from the first slot after it
BUSINESS_DAYS = list(WEEKDAYS[:5])

# IANA name -> the Windows name an ADF ScheduleTrigger's timeZone takes. Small and explicit: any other zone is refused.
ADF_TIME_ZONES: dict[str, str] = {
    "UTC": "UTC", "Etc/UTC": "UTC",
    "Europe/London": "GMT Standard Time", "Europe/Dublin": "GMT Standard Time",
    "Europe/Paris": "Romance Standard Time", "Europe/Brussels": "Romance Standard Time",
    "Europe/Berlin": "W. Europe Standard Time", "Europe/Amsterdam": "W. Europe Standard Time",
    "Europe/Zurich": "W. Europe Standard Time", "Europe/Luxembourg": "W. Europe Standard Time",
    "America/New_York": "Eastern Standard Time", "America/Chicago": "Central Standard Time",
    "America/Los_Angeles": "Pacific Standard Time", "America/Toronto": "Eastern Standard Time",
    "Asia/Kolkata": "India Standard Time", "Asia/Singapore": "Singapore Standard Time",
    "Asia/Hong_Kong": "China Standard Time", "Asia/Shanghai": "China Standard Time",
    "Asia/Tokyo": "Tokyo Standard Time", "Asia/Dubai": "Arabian Standard Time",
    "Australia/Sydney": "AUS Eastern Standard Time",
}


class JobSettings(BaseModel):
    """The feed's settings in force (each None or empty when not set)."""

    model_config = ConfigDict(frozen=True)

    schedule: ScheduleInput | None = None
    dependencies: list[str] = []  # feed codes
    sla: SlaTableInput | None = None  # phase 7.39: events on teams
    file_pattern: str | None = None


class AdfExported(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcome: Literal["adf_exported"] = "adf_exported"
    files: dict[str, str]


class AdfTimezoneUnknown(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcome: Literal["adf_timezone_unknown"] = "adf_timezone_unknown"
    timezone: str
    message: str


def to_text(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _schedule(s: ScheduleInput | None) -> dict | None:
    if s is None:
        return None
    if s.kind == "one_time":
        return {"kind": "one_time"}
    out: dict = {"kind": "recurring", "frequency": s.frequency}
    if s.frequency == "weekly":
        out["weekday"] = WEEKDAYS[s.weekday or 0]
    if s.frequency == "monthly":
        out["day_of_month"] = s.day_of_month
    out |= {"expected_time": f"{s.expected_time:%H:%M}", "wait_minutes": s.grace_minutes, "timezone": s.timezone}
    return out


def _sla(sla: SlaTableInput | None) -> dict | None:
    """Phase 7.39 (plan, assumption 16): the events and their ladders, ids only (no name, address or number)."""
    if sla is None:
        return None
    return {"events": [{"event": e.event, "sla_minutes": e.sla_minutes,
                        "ladder": [{"level": r.level, "after": r.after, "side": r.side, "team_id": str(r.team_id),
                                    "channels": list(r.channels), "impact": r.impact}
                                   for r in sorted(e.ladder, key=lambda r: (r.side != "receiver", r.level, str(r.team_id)))]}
                       for e in sla.events]}


def job_definition(feed_code: str, feed_name: str, settings: JobSettings) -> dict:
    return {
        "format": JOB_FORMAT,
        "feed_code": feed_code,
        "feed_name": feed_name,
        "program": {"duckdb": f"pipeline/{feed_code}.py", "spark": f"pipeline/{feed_code}_spark.py"},
        "input": {"file_pattern": settings.file_pattern},
        "schedule": _schedule(settings.schedule),
        "dependencies": sorted(settings.dependencies),
        "sla": _sla(settings.sla),
        "on_complete": {"step": "report"},
    }


def _expr(value: str) -> dict:
    return {"value": value, "type": "Expression"}


def _after(activity: str, condition: str = "Succeeded") -> list[dict]:
    return [{"activity": activity, "dependencyConditions": [condition]}]


def _pipeline(job: dict) -> dict:
    code = job["feed_code"]
    base = "pipeline().parameters.amazeBaseUrl"
    check = "activity('Check dependencies').output"
    report_body = ('{"feed_code": "@{pipeline().parameters.feedCode}", "adf_run_id": "@{pipeline().RunId}", '
                   '"outcome": "@{activity(\'Run feed program\').Status}"}')
    return {"name": f"amaze_{code}", "properties": {
        "description": f"Amaze feed {code}: generated from jobs/{code}.job.json. Do not edit.",
        "parameters": {"amazeBaseUrl": {"type": "String", "defaultValue": ""},
                       "feedCode": {"type": "String", "defaultValue": code}},
        "activities": [
            {"name": "Check dependencies", "type": "WebActivity", "dependsOn": [],
             "typeProperties": {"method": "GET", "url": _expr(
                 f"@concat({base}, '/api/amaze/scheduler/feeds/', pipeline().parameters.feedCode, '/dependencies')")}},
            {"name": "Dependencies ready", "type": "IfCondition", "dependsOn": _after("Check dependencies"),
             "typeProperties": {
                 "expression": _expr(f"@equals({check}.outcome, 'dependencies_ready')"),
                 "ifFalseActivities": [{"name": "Waiting on dependency", "type": "Fail", "typeProperties": {
                     "message": _expr(f"@{check}.message"), "errorCode": "waiting_on_dependency"}}]}},
            {"name": "Run feed program", "type": "DatabricksSparkPython", "dependsOn": _after("Dependencies ready"),
             "linkedServiceName": {"referenceName": DATABRICKS_LINKED_SERVICE, "type": "LinkedServiceReference"},
             "typeProperties": {"pythonFile": f"dbfs:/amaze/{job['program']['spark']}",
                                "parameters": [f"@{{{check}.input_path}}"]}},
            {"name": "Report completion", "type": "WebActivity", "dependsOn": _after("Run feed program", "Completed"),
             "typeProperties": {"method": "POST", "headers": {"Content-Type": "application/json"},
                                "url": _expr(f"@concat({base}, '/api/amaze/scheduler/runs')"),
                                "body": _expr(report_body)}},
        ]}}


def _trigger(job: dict, zone: str) -> dict:
    s = job["schedule"]
    hours, minutes = (int(p) for p in s["expected_time"].split(":"))
    schedule: dict = {"hours": [hours], "minutes": [minutes]}
    frequency = {"daily": "Day", "business_days": "Week", "weekly": "Week", "monthly": "Month"}[s["frequency"]]
    if s["frequency"] == "business_days":
        schedule["weekDays"] = BUSINESS_DAYS
    elif s["frequency"] == "weekly":
        schedule["weekDays"] = [s["weekday"]]
    elif s["frequency"] == "monthly":
        schedule["monthDays"] = [-1 if s["day_of_month"] == "last" else int(s["day_of_month"])]
    code = job["feed_code"]
    return {"name": f"amaze_{code}_schedule", "properties": {
        "description": f"Amaze feed {code}: generated from jobs/{code}.job.json. Do not edit.",
        "type": "ScheduleTrigger",
        "typeProperties": {"recurrence": {
            "frequency": frequency, "interval": 1,
            "startTime": TRIGGER_START + ("Z" if zone == "UTC" else ""),  # ADF: Z for UTC only
            "timeZone": zone, "schedule": schedule}},
        "pipelines": [{"pipelineReference": {"referenceName": f"amaze_{code}", "type": "PipelineReference"},
                       "parameters": {"feedCode": code}}]}}


def adf_export(job: dict) -> AdfExported | AdfTimezoneUnknown:
    code, s = job["feed_code"], job["schedule"]
    files = {f"adf/{code}/pipeline.json": to_text(_pipeline(job))}
    if s and s["kind"] == "recurring":
        zone = ADF_TIME_ZONES.get(s["timezone"])
        if zone is None:
            return AdfTimezoneUnknown(timezone=s["timezone"], message=(
                f"The time zone {s['timezone']} has no Azure Data Factory name in Amaze's table: nothing was exported."))
        files[f"adf/{code}/trigger.json"] = to_text(_trigger(job, zone))
    return AdfExported(files=files)
