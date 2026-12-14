"""Alembic migrations on the test database: one head, upgrade/downgrade/upgrade, models match tables."""

from __future__ import annotations

import json
import uuid

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import alembic_config

HEAD = "0061"  # old: "0060" (phase 7.40), "0059" (phase 7.39), "0058" (phase 7.38), "0057" (phase 7.37c), "0056" (phase 7.37b), "0055" (phase 7.37a), "0054" (phase 7.36d), "0053" (phase 7.31b), "0052" (phase 7.35: file patterns),"0051" (phase 7.34: api keys), "0050" (phase 7.32b: rule references), "0049" (phase 7.32a: feed dependencies), "0048" (phase 7.33b: rule_errors), "0047" (phase 7.31: SLAs), "0046" (phase 7.30: column_held), "0045" (phase 7.27: get this data), "0044" (phase 7.26: exception manager reports), "0043" (phase 7.26 T1: exception_manager roles), "0042" (phase 7.25 T1: defects), "0041" (phase 7.23 T4: impact_records), "0040" (phase 7.22 T3: column requests),"0039" (phase 7.21 T1: feed_schedules), "0038" (phase 7.21 T1: feed_schedules), "0037" (phase 7.19 T1: glossary_import), "0036" (phase 7.17 T2: pipeline_runs), "0035" (phase 7.16 T1: amaze_erase_profiles), "0034" (phase 7.14 T2: exception fixes), "0033" (phase 7.14 T1: amaze_value_pattern), "0032" (phase 7.13: the chain of drafts), "0031" (phase 7.12, T4: rule-made proposals), "0030" (T3: code versions), "0029" (T1: profile actions), "0028" (phase 7.12, T7), "0027" (phase 7.12, T7: manual items), "0026" (phase 7.9: pause and delete of a feed)
TABLES = {
    "proposal_log", "notifications", "proposals", "approvals", "glossary_elements", "requirements", "feeds",
    "mappings", "rules", "loads", "products",
}
PHASE_2_TABLES = {  # migration 0006
    "product_elements", "product_grants", "requirement_elements", "requirement_terms", "consumer_requests",
}
PHASE_3_TABLES = {"source_choices", "source_fetches", "requirement_scopes",  # migrations 0008 and 0009
                  "proposal_log_discards"}  # 0012
PHASE_4_TABLES = {"feed_profiles", "feed_signoffs", "feed_registrations"}  # 0014
PHASE_5_TABLES = {"glossary_runs"}  # 0016
PHASE_6_TABLES = {"feed_go_lives", "load_stages", "standard_records"}  # 0018
PHASE_7_TABLES = {"load_certifications"}  # 0019
PHASE_78_TABLES = {"amaze_settings", "upload_sources", "transformations", "feed_key_policies",  # 0020, 0021, 0023
                   "onboarding_sessions", "onboarding_events", "onboarding_jobs"}  # 0024
TABLES |= (PHASE_2_TABLES | PHASE_3_TABLES | PHASE_4_TABLES | PHASE_5_TABLES | PHASE_6_TABLES | PHASE_7_TABLES
           | PHASE_78_TABLES)


def _tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_single_head(test_database_url):
    script = ScriptDirectory.from_config(alembic_config(test_database_url))
    assert script.get_heads() == [HEAD]


def test_upgrade_downgrade_upgrade(migrated_engine, test_database_url):
    config = alembic_config(test_database_url)
    try:
        command.upgrade(config, "head")
        assert TABLES <= _tables(test_database_url)
        command.downgrade(config, "base")
        assert not TABLES & _tables(test_database_url)
        command.upgrade(config, "head")
        assert TABLES <= _tables(test_database_url)
    finally:
        command.upgrade(config, "head")  # leave the schema at head for the other tests


def test_orm_models_match_migrations(migrated_engine):
    """The tables declared in code and the tables the migrations build must not drift apart."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from migrations.models import metadata

    def only_modelled(obj, name, type_, reflected, compare_to):
        return type_ != "table" or name in metadata.tables

    with migrated_engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"include_object": only_modelled, "compare_server_default": True}
        )
        diff = compare_metadata(context, metadata)
    assert diff == [], f"models and migrations differ: {diff}"


def test_proposal_log_columns(migrated_engine):
    columns = {c["name"] for c in inspect(migrated_engine).get_columns("proposal_log")}
    assert columns == {
        "id", "created_at", "agent_name", "provider", "model", "model_version", "prompt_id",
        "prompt_version", "input_ref", "output", "raw_ref", "latency_ms",
    }  # 0011 added discarded_reason; 0012 moved discards to proposal_log_discards and dropped it


def test_notifications_columns(migrated_engine):
    columns = {c["name"] for c in inspect(migrated_engine).get_columns("notifications")}
    assert columns == {"id", "created_at", "recipient", "subject", "body", "link", "read_at"}


def test_proposal_audit_view_exists(migrated_engine):
    assert "proposal_audit" in inspect(migrated_engine).get_view_names()


def test_0002_refuses_to_drop_a_recorded_decision(migrated_engine, test_database_url):
    """Upgrading from 0001 must stop rather than lose a decision stored in proposal_log."""
    config = alembic_config(test_database_url)
    row_id = uuid.uuid4()
    try:
        command.downgrade(config, "0001")
        with migrated_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO proposal_log (id, agent_name, provider, model, model_version, prompt_id, "
                    "prompt_version, input_ref, output, latency_ms, status, decided_by, decided_at) VALUES "
                    "(:id, 'a', 'mock', 'mock', '1', 'p', 'v1', 'ref', '{}', 0, 'approved', 'dev-checker', now())"
                ),
                {"id": row_id},
            )
        with pytest.raises(DBAPIError, match="would lose"):
            command.upgrade(config, "0002")
    finally:
        with migrated_engine.begin() as connection:
            version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            if version == "0001":
                connection.execute(text("DELETE FROM proposal_log WHERE id = :id"), {"id": row_id})
        command.upgrade(config, "head")


# ---------------------------------------------------------------- phase 2: migration 0006


def test_0006_refuses_when_products_has_rows(migrated_engine, test_database_url):
    """Upgrading from 0005 must stop rather than invent an owner and a visibility for a product."""
    config = alembic_config(test_database_url)
    try:
        command.downgrade(config, "0005")
        with migrated_engine.begin() as connection:
            connection.execute(
                text("INSERT INTO products (code, name, domain) VALUES ('before_0006', 'Before 0006', 'pricing')")
            )
        with pytest.raises(DBAPIError, match="migration 0006"):
            command.upgrade(config, "0006")
    finally:
        with migrated_engine.begin() as connection:
            version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            if version == "0005":
                connection.execute(text("DELETE FROM products WHERE code = 'before_0006'"))
        command.upgrade(config, "head")


def _check_constraints(engine, table: str) -> set[str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT conname FROM pg_constraint WHERE contype = 'c' AND conrelid = to_regclass(:t)"), {"t": table}
        )
        return {name for (name,) in rows}


def test_no_constraint_name_repeats_its_prefix(migrated_engine):
    """A full name passed through the naming convention gets its prefix twice (ck_x_ck_x_...).
    Migration 0007 renamed the ones 0002 to 0004 created; this keeps any from coming back."""
    with migrated_engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT c.conrelid::regclass::text, c.conname FROM pg_constraint c "
            "JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.oid = current_schema()::regnamespace"
        )).all()
    def repeats(table: str, name: str) -> bool:
        prefix = f"{name.split('_')[0]}_{table}_"  # ck_products_, uq_feeds_, ...
        return name.startswith(prefix + prefix)

    assert sorted(f"{table}.{name}" for table, name in rows if repeats(table, name)) == []


def test_0006_check_constraints_have_the_convention_names(migrated_engine):
    """A full name passed through the naming convention is prefixed twice (ck_products_ck_products_...),
    as 0002 to 0004 did. 0006 marks its names as final with op.f()."""
    assert {"ck_products_owner_present", "ck_products_visibility"} <= _check_constraints(migrated_engine, "products")
    for table in sorted(PHASE_2_TABLES):
        doubled = {name for name in _check_constraints(migrated_engine, table) if f"ck_{table}_ck_" in name}
        assert doubled == set(), table


# ---------------------------------------------------------------- checks on nullable columns

# A check that evaluates to NULL passes, so a check on a nullable column must be read with NULL in mind.
# Every such check is listed here with why NULL is handled; a new one fails this test until it is
# reviewed and added (audit at phase 3 checkpoint 2).
REVIEWED_NULLABLE_CHECKS = {
    "external_job_runs.ck_external_job_runs_detail": "NULL allowed (no detail); a blank detail is refused",  # 0061
    "external_jobs.ck_external_jobs_description": "NULL allowed (no description); a blank description is refused",  # 0061
    "consumer_requests.ck_consumer_requests_requirement_matches_outcome":
        "IS NOT NULL on requirement_id; outcome is NOT NULL: never NULL",
    "feeds.ck_feeds_connector":
        "NULL connector passes on purpose: a feed without a source",
    "feeds.ck_feeds_connector_has_source_ref": "IS NULL / IS NOT NULL only: never NULL",
    "feeds.ck_feeds_registered_at_matches_stage": "IS NOT NULL; stage is NOT NULL: never NULL",
    "feeds.ck_feeds_registered_has_owner": "IS NOT NULL; stage is NOT NULL: never NULL",
    "feeds.ck_feeds_source_and_connector_together": "IS NULL on both sides: never NULL",
    "glossary_elements.ck_glossary_elements_proposal_unless_seed":
        "IS NULL; created_by is NOT NULL: never NULL",
    "pipeline_runs.ck_pipeline_runs_commit_hash":
        "NULL passes on purpose (the commit stage failed); trg_pipeline_runs_guard needs a hash exactly when it passed",
    "proposals.ck_proposals_decided_at_matches_status": "IS NULL; status is NOT NULL: never NULL",
    "source_fetches.ck_source_fetches_down_has_a_reason":
        "detail IS NOT NULL spelt out before btrim (fixed before 0008 was applied)",
    "source_fetches.ck_source_fetches_fetched_has_a_file":
        "size_bytes IS NOT NULL spelt out before > 0 (fixed before 0008 was applied)",
    # 0052 (phase 7.35). Each has its NULL case in test_file_pattern.py.
    "source_fetches.ck_source_fetches_as_of_only_fetched":
        "NULL as_of_date passes on purpose (no pattern); outcome is NOT NULL",
    "feed_file_patterns.ck_feed_file_patterns_pattern": "NULL passes on purpose: a version with no pattern",
    # 0053 (phase 7.31b). Each spells out its NULL case; test_contacts.py and test_stakeholders.py write both kinds.
    "contacts.ck_contacts_user_id": "NULL user_id passes on purpose: a contact outside the app",
    "message_sends.ck_message_sends_reason_source": "every nullable column is tested with IS NULL / IS NOT NULL only",
    "message_sends.ck_message_sends_channel_target": "every nullable column is tested with IS NULL / IS NOT NULL only",
    # 0009 (phase 3 plan, assumption 50). Each has a NULL case in test_db_source_guards.py.
    "source_choices.ck_source_choices_basis":
        "NULL basis passes on purpose (a release); ck_source_choices_selection_or_release needs it on a selection",
    "source_choices.ck_source_choices_reason":
        "NULL reason passes on purpose (a selection); ck_source_choices_selection_or_release needs it on a release",
    "source_choices.ck_source_choices_selection_or_release":
        "IS NULL / IS NOT NULL on basis and reason; action is NOT NULL: never NULL",
    "source_choices.ck_source_choices_pick_has_its_acceptance":
        "COALESCE(basis, '') and IS NOT NULL only: never NULL",
    "source_choices.ck_source_choices_decided_by_only_for_a_person":
        "COALESCE on basis and reason, IS NOT NULL on decided_by: never NULL",
    "source_choices.ck_source_choices_conditions_are_an_object":
        "accepted_conditions IS NULL OR ... spelt out before jsonb_typeof",
    # 0014 (phase 4 plan, section 6). Each has its NULL cases in test_db_onboarding_guards.py.
    "feed_profiles.ck_feed_profiles_profiled_has_rows":
        "row_count IS NOT NULL and detail IS NULL spelt out; outcome is NOT NULL: never NULL",
    "feed_profiles.ck_feed_profiles_spec_only_has_a_reason":
        "COALESCE(row_count, 0) and detail IS NOT NULL spelt out before btrim: never NULL",
    # 0016 (phase 5 plan, section 6). Each has its NULL cases in test_db_configuration_guards.py.
    "glossary_runs.ck_glossary_runs_running_has_a_lease": "IS NOT NULL on lease_until; status is NOT NULL: never NULL",
    "glossary_runs.ck_glossary_runs_failed_has_an_error": "IS NOT NULL on error; status is NOT NULL: never NULL",
    "glossary_runs.ck_glossary_runs_done_has_results": "IS NOT NULL on results; status is NOT NULL: never NULL",
    "glossary_runs.ck_glossary_runs_finished_at_matches_status":
        "IS NOT NULL on finished_at; status is NOT NULL: never NULL",
    "glossary_runs.ck_glossary_runs_call_only_when_done": "IS NULL on proposal_log_id; status is NOT NULL: never NULL",
    # 0017 (phase 5 plan, section 17). Its NULL cases (no feed, a JSON null column) are in
    # test_db_configuration_guards.py.
    "proposals.ck_proposals_names_a_column":
        "feed_id IS NOT NULL spelt out; COALESCE(jsonb_typeof(...) = 'string', false) for a missing or null "
        "source_field; kind and payload are NOT NULL: never NULL",
    # 0028 (phase 7.12, T7). Their NULL cases are in test_db_manual_items.py.
    "proposals.ck_proposals_origin_matches_source":
        "proposal_log_id IS NULL / author IS NULL spelt out on both branches; length(btrim(author)) is only reached "
        "when author IS NOT NULL; origin is NOT NULL: never NULL",
    "proposals.ck_proposals_manual_kinds":
        "origin = 'agent' first (NOT NULL); a manual row needs feed_id IS NOT NULL spelt out; kind is NOT NULL",
    # 0031 (phase 7.12, T4)
    "proposals.ck_proposals_rule_made_kinds": "origin is NOT NULL; feed_id IS NOT NULL spelt out on the rule branch",
    # 0029 (phase 7.12, T1)
    "proposals.ck_proposals_names_a_feed_for_actions": "kind is NOT NULL; feed_id IS NOT NULL spelt out on the branch",
    # 0018 (phase 6 plan, section 6). Their NULL cases are in test_db_rule_guards.py and test_db_load_guards.py.
    "proposals.ck_proposals_names_a_rule":
        "feed_id IS NOT NULL spelt out; COALESCE(jsonb_typeof(...) = 'string', false) for a missing or null "
        "rule_key or sql; kind and payload are NOT NULL: never NULL",
    "loads.ck_loads_purpose_fits":
        "go_live_id IS NOT NULL / IS NULL spelt out on both sides; purpose is NOT NULL: never NULL",
    # 0023 (phase 7.8, task 4.1). Its NULL cases are in test_db_transformation_guards.py.
    "proposals.ck_proposals_names_a_transformation":
        "feed_id IS NOT NULL spelt out; COALESCE(jsonb_typeof(...) = 'string', false) for a missing or null "
        "source_field; kind and payload are NOT NULL: never NULL",
    # 0024 (phase 7.8, task 5.2). Their NULL cases are in test_proposal_edit.py and
    # test_db_onboarding_session_guards.py.
    "proposals.ck_proposals_edited_from_and_by_together": "IS NULL on both sides: never NULL",
    "proposals.ck_proposals_edited_by": "edited_by IS NULL OR ...: never NULL",
    "onboarding_jobs.ck_onboarding_jobs_running_has_a_lease": "IS NOT NULL on lease_until; status is NOT NULL: never NULL",
    "onboarding_jobs.ck_onboarding_jobs_failed_has_an_error": "IS NOT NULL on error; status is NOT NULL: never NULL",
    "onboarding_jobs.ck_onboarding_jobs_finished_at_matches_status":
        "IS NOT NULL on finished_at; status is NOT NULL: never NULL",
    # 0025 (phase 7.8, task 6.1). Its NULL case (an element with no unit) is in test_db_configuration_guards.py.
    "glossary_elements.ck_glossary_elements_unit": "unit IS NULL OR ...: never NULL",
    # 0019 (phase 7 plan, section 6). Their NULL case (a load with no arrival) is in test_db_arrival_guards.py.
    "loads.ck_loads_content_sha256": "content_sha256 IS NULL OR ...: never NULL",
    "loads.ck_loads_arrival_outcome": "arrival_outcome IS NULL OR ...: never NULL",
    # 0034 (phase 7.14). Their NULL cases are in tests/test_db_exception_guards.py.
    "proposals.ck_proposals_exception_fix":
        "kind is NOT NULL; feed_id IS NOT NULL spelt out; each JSON test wrapped in COALESCE(..., false)",
    # 0035 (phase 7.15). Their NULL cases are in tests/test_db_report_guards.py.
    "reports.ck_reports_narrative_fits_status":
        "narrative_status is NOT NULL; IS NOT NULL spelt out on every branch: never NULL",
    # 0039 (phase 7.21). Their NULL cases are in tests/test_db_feed_schedules.py.
    "feed_schedules.ck_feed_schedules_frequency": "frequency IS NULL OR ...: NULL is a one_time schedule; recurring needs one",
    "feed_schedules.ck_feed_schedules_weekday": "weekday IS NULL OR ...: NULL is any frequency but weekly; weekly needs one",
    "feed_schedules.ck_feed_schedules_day_of_month":
        "day_of_month IS NULL OR ...: NULL is any frequency but monthly; monthly needs one",
    "feed_schedules.ck_feed_schedules_one_time_has_no_schedule": "kind is NOT NULL; every test is IS NULL: never NULL",
    "feed_schedules.ck_feed_schedules_recurring_has_frequency_and_time":
        "kind is NOT NULL; every test is IS NOT NULL: never NULL",
    "feed_schedules.ck_feed_schedules_weekly_has_weekday": "IS DISTINCT FROM and IS NOT NULL spelt out: never NULL",
    "feed_schedules.ck_feed_schedules_weekday_only_weekly": "IS NULL and IS NOT DISTINCT FROM spelt out: never NULL",
    "feed_schedules.ck_feed_schedules_monthly_has_day": "IS DISTINCT FROM and IS NOT NULL spelt out: never NULL",
    "feed_schedules.ck_feed_schedules_day_only_monthly": "IS NULL and IS NOT DISTINCT FROM spelt out: never NULL",
    # 0038 (phase 7.19). Its NULL cases are in tests/test_db_glossary_import.py.
    "proposals.ck_proposals_glossary_import_shape":
        "kind and origin are NOT NULL; feed_id and requirement_id IS NULL spelt out; each JSON test wrapped in "
        "COALESCE(..., false)",
    "loads.ck_loads_rerun_by_names_a_person": "rerun_by IS NULL OR ...: never NULL",
    "loads.ck_loads_rerun_has_reason":
        "IS NULL on both sides of the first branch; COALESCE(length(btrim(rerun_reason)) > 0, false): never NULL",
    # 0042 (phase 7.25). Their NULL cases are in tests/test_db_defects.py.
    "defects.ck_defects_feed_code_with_feed": "feed_id IS NULL OR COALESCE(..., false): never NULL",
    "defects.ck_defects_product_code_with_product": "product_id IS NULL OR COALESCE(..., false): never NULL",
    "defect_events.ck_defect_events_to_value": "the whole test is wrapped in COALESCE(..., false): never NULL",
    # 0045 (phase 7.27). Its NULL cases are in tests/test_db_query_proposals.py.
    "proposals.ck_proposals_names_a_query":
        "kind is NOT NULL; feed_id and requirement_id IS NULL spelt out; each JSON test wrapped in COALESCE(..., false)",
    # 0045 (phase 7.27, T3). Their NULL cases are in tests/test_db_query_runs.py.
    "query_runs.ck_query_runs_proposed_spec_hash": "proposed_spec_hash IS NULL OR COALESCE(..., false): never NULL",
    "query_runs.ck_query_runs_saved_query_pair": "(saved_query_id IS NULL) = (saved_query_version IS NULL): never NULL",
    # 0051 (phase 7.34). Its NULL cases are in tests/test_db_api_keys.py.
    "query_runs.ck_query_runs_api_key":
        "api_key_id IS NULL OR (saved_query_id IS NOT NULL AND kind IN (...)): IS [NOT] NULL tests and a NOT NULL kind, never NULL",
    # 0047 (phase 7.31). Their NULL cases are in tests/test_db_sla.py.
    "sla_breaches.ck_sla_breaches_due_or_load": "event is NOT NULL; due_at and load_id only in IS (NOT) NULL tests: never NULL",
    "sla_configs.ck_sla_configs_running_long_minutes": "running_long_minutes IS NULL OR ...: never NULL",
    # 0055 (phase 7.37a). Its NULL cases (one of the two NULL, an unknown kind) are in tests/test_master_source.py.
    "feed_master_sources.ck_feed_master_sources_kind_and_provider":
        "both IS NULL, or both IS NOT NULL AND equal to a constant: never NULL",
    "mastering_runs.ck_mastering_runs_outcome":
        "outcome is NOT NULL; error only in IS (NOT) NULL tests before length(): never NULL (test_mastering.py)",
    # 0056 (phase 7.37b)
    "security_xref.ck_security_xref_invalid_reason": "invalid_reason IS NULL OR ...: never NULL",
    # 0057 (phase 7.37c)
    "security_source_values.ck_security_source_values_invalid_reason": "invalid_reason IS NULL OR ...: never NULL",
    # 0058 (phase 7.38). Its NULL cases are in tests/test_db_rule_specs.py.
    "proposals.ck_proposals_names_a_rule_spec":
        "kind is NOT NULL; feed_id and requirement_id IS NULL spelt out; each JSON test wrapped in COALESCE(..., false)",
    # 0059 (phase 7.39). Their NULL cases are in tests/test_teams.py and tests/test_sla_teams.py.
    "teams.ck_teams_group_email": "group_email IS NULL OR ...: never NULL",
    "teams.ck_teams_on_call": "on_call IS NULL OR ...: never NULL",
    "sla_config_events.ck_sla_config_events_sla_minutes":
        "event is NOT NULL; sla_minutes IS NOT NULL spelt out before BETWEEN, IS NULL on the other branch: never NULL",
    "sla_ladder_steps.ck_sla_ladder_steps_impact":
        "level is NOT NULL; impact IS NULL / IS NOT NULL spelt out before length(): never NULL",
    "escalation_team_sends.ck_escalation_team_sends_channel_status":
        "channel and status are NOT NULL; address only in IS NULL: never NULL",
}


def test_every_check_on_a_nullable_column_is_reviewed(migrated_engine):
    with migrated_engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT DISTINCT c.conrelid::regclass::text || '.' || c.conname FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
            "WHERE c.contype = 'c' AND c.connamespace = current_schema()::regnamespace AND NOT a.attnotnull"
        )).scalars().all()
    assert sorted(rows) == sorted(REVIEWED_NULLABLE_CHECKS)


# ---------------------------------------------------------------- phase 3a: migration 0008


def test_0008_downgrade_refuses_while_a_requirement_is_source_selected(migrated_engine, test_database_url):
    """0007's status list has no source_selected: the downgrade stops instead of failing half-way."""
    config = alembic_config(test_database_url)
    row_id = uuid.uuid4()
    try:
        with migrated_engine.begin() as connection:
            connection.execute(
                text("INSERT INTO requirements (id, requester_id, title, status) "
                     "VALUES (:id, 'dev-requester', 'T', 'source_selected')"),
                {"id": row_id},
            )
        with pytest.raises(DBAPIError, match="migration 0008"):
            command.downgrade(config, "0007")
    finally:
        with migrated_engine.begin() as connection:
            connection.execute(text("DELETE FROM requirements WHERE id = :id"), {"id": row_id})
        command.upgrade(config, "head")


@pytest.fixture
def scratch_schema(test_database_url):
    """(engine, url) on a new, empty schema of amaze_test; dropped afterwards. For tests that must leave
    rows in append-only tables, which cannot be deleted row by row."""
    from sqlalchemy.engine import make_url

    schema = f"migration_check_{uuid.uuid4().hex[:8]}"
    base = create_engine(test_database_url)
    with base.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    url = make_url(test_database_url).update_query_dict({"options": f"-csearch_path={schema}"})
    url_text = url.render_as_string(hide_password=False)
    engine = create_engine(url_text)
    try:
        yield engine, url_text
    finally:
        engine.dispose()
        with base.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        base.dispose()


def _a_3a_choice(connection) -> uuid.UUID:
    """A requirement selected to a known source, written as 0008 knows it. Returns the requirement id."""
    requirement_id, feed_id = uuid.uuid4(), uuid.uuid4()
    connection.execute(text("INSERT INTO requirements (id, requester_id, title, status) "
                            "VALUES (:id, 'dev-requester', 'volume', 'source_selected')"), {"id": requirement_id})
    connection.execute(text("INSERT INTO feeds (id, code, name, source_code, connector, source_ref) VALUES "
                            "(:id, 'syn_x', 'X', 'syn_x', 'local_file', 'files/x.csv')"), {"id": feed_id})
    connection.execute(text("INSERT INTO source_choices (requirement_id, feed_id, source_code, basis) "
                            "VALUES (:r, :f, 'syn_x', 'known_source')"), {"r": requirement_id, "f": feed_id})
    return requirement_id


def test_0009_makes_existing_choices_version_1_selected(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0008")
    with engine.begin() as connection:
        requirement_id = _a_3a_choice(connection)
    command.upgrade(config, "0009")
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT version, action, basis, reason, proposal_id, accepted_conditions, decided_by "
            "FROM source_choices WHERE requirement_id = :r"), {"r": requirement_id}).one()
        defaults = connection.execute(text(
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'source_choices' AND column_name IN ('version', 'action') "
            "AND table_schema = current_schema()")).all()
    assert tuple(row) == (1, "selected", "known_source", None, None, None, None)
    assert sorted(defaults) == [("action", None), ("version", None)]  # the defaults were only for existing rows


@pytest.mark.parametrize("case", ["a 3b status", "a release"])
def test_0009_downgrade_refuses_when_3b_rows_exist(scratch_schema, case):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0009")
    with engine.begin() as connection:
        if case == "a 3b status":
            connection.execute(text("INSERT INTO requirements (requester_id, title, status) "
                                    "VALUES ('dev-requester', 'T', 'awaiting_scope_confirmation')"))
        else:
            requirement_id, feed_id = uuid.uuid4(), uuid.uuid4()
            connection.execute(text("INSERT INTO requirements (id, requester_id, title, status) "
                                    "VALUES (:id, 'dev-requester', 'T', 'source_selected')"), {"id": requirement_id})
            connection.execute(text("INSERT INTO feeds (id, code, name, source_code, connector, source_ref) "
                                    "VALUES (:id, 'syn_x', 'X', 'syn_x', 'local_file', 'files/x.csv')"),
                               {"id": feed_id})
            for version, action, basis, reason in ((1, "selected", "known_source", None),
                                                   (2, "released", None, "source_down_n_days")):
                connection.execute(text(
                    "INSERT INTO source_choices (requirement_id, version, action, feed_id, source_code, basis, "
                    "reason) VALUES (:r, :v, :a, :f, 'syn_x', :b, :reason)"),
                    {"r": requirement_id, "v": version, "a": action, "f": feed_id, "b": basis, "reason": reason})
    with pytest.raises(DBAPIError, match="migration 0009"):
        command.downgrade(config, "0008")


def test_0009_downgrade_restores_0008_when_there_are_no_3b_rows(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0008")
    with engine.begin() as connection:
        _a_3a_choice(connection)
    command.upgrade(config, "0009")
    command.downgrade(config, "0008")
    with engine.connect() as connection:
        columns = {c["name"] for c in inspect(connection).get_columns("source_choices")}
        unique = {u["name"] for u in inspect(connection).get_unique_constraints("source_choices")}
    assert columns == {"id", "created_at", "requirement_id", "feed_id", "source_code", "basis"}
    assert unique == {"uq_source_choices_requirement_id"}
    assert "requirement_scopes" not in inspect(engine).get_table_names()


def test_0012_moves_a_0011_discard_into_its_own_table(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0011")
    with engine.begin() as connection:
        log_id = connection.execute(text(
            "INSERT INTO proposal_log (agent_name, provider, model, model_version, prompt_id, prompt_version, "
            "input_ref, output, latency_ms, discarded_reason) VALUES "
            "('a', 'mock', 'mock', '1', 'p', 'v1', 'ref', '{}', 0, 'moved on') RETURNING id")).scalar_one()
    command.upgrade(config, "0012")
    with engine.connect() as connection:
        moved = connection.execute(text("SELECT proposal_log_id, reason FROM proposal_log_discards")).all()
    assert moved == [(log_id, "moved on")]


def test_0014_adds_the_third_release_reason_and_keeps_existing_rows(scratch_schema):
    """Note 4c of the phase 3 plan: the reason list grows in a new migration; 0009 is never edited."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0008")
    with engine.begin() as connection:
        requirement = _a_3a_choice(connection)
    command.upgrade(config, "0013")
    with engine.begin() as connection:  # released by its requester, as 0013 knows it
        feed = connection.execute(text("SELECT feed_id FROM source_choices WHERE requirement_id = :r"),
                                  {"r": requirement}).scalar_one()
        connection.execute(text(
            "INSERT INTO source_choices (requirement_id, version, action, feed_id, source_code, reason, decided_by) "
            "VALUES (:r, 2, 'released', :f, 'syn_x', 'requester_asked', 'dev-requester')"), {"r": requirement, "f": feed})
        candidate = connection.execute(text("SELECT count(*) FROM feeds WHERE stage = 'candidate'")).scalar_one()
    command.upgrade(config, "0014")
    with engine.connect() as connection:
        reasons = connection.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_source_choices_reason' "
            "AND connamespace = current_schema()::regnamespace")).scalar_one()
        kept = connection.execute(text("SELECT version, action, reason FROM source_choices WHERE requirement_id = :r "
                                       "ORDER BY version"), {"r": requirement}).all()
    assert "candidate_rejected" in reasons
    assert kept == [(1, "selected", None), (2, "released", "requester_asked")]
    assert candidate >= 1  # the existing feed is a candidate, which the new stage guard accepts


def test_0014_downgrade_refuses_when_phase_4_rows_exist(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0014")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_a', 'A') RETURNING id")).scalar_one()
        fetch = connection.execute(text("INSERT INTO source_fetches (feed_id, outcome, blob_ref, size_bytes) "
                                        "VALUES (:f, 'fetched', 'raw/a.csv', 1) RETURNING id"), {"f": feed}).scalar_one()
        connection.execute(text(
            "INSERT INTO feed_profiles (feed_id, version, fetch_id, outcome, row_count, columns, coverage, spec, "
            "detail, engine, profiled_by) VALUES (:f, 1, :x, 'spec_only_low_confidence', 0, '[]', '[]', '{}', "
            "'No data rows.', 'duckdb', 'b')"), {"f": feed, "x": fetch})
    with pytest.raises(DBAPIError, match="migration 0014"):
        command.downgrade(config, "0013")


def test_0016_downgrade_refuses_when_a_glossary_run_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0016")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_a', 'A') RETURNING id")).scalar_one()
        fetch = connection.execute(text("INSERT INTO source_fetches (feed_id, outcome, blob_ref, size_bytes) "
                                        "VALUES (:f, 'fetched', 'raw/a.csv', 1) RETURNING id"), {"f": feed}).scalar_one()
        profile = connection.execute(text(
            "INSERT INTO feed_profiles (feed_id, version, fetch_id, outcome, row_count, columns, coverage, spec, "
            "detail, engine, profiled_by) VALUES (:f, 1, :x, 'spec_only_low_confidence', 0, '[]', '[]', '{}', "
            "'No data rows.', 'duckdb', 'b') RETURNING id"), {"f": feed, "x": fetch}).scalar_one()
        connection.execute(text("INSERT INTO glossary_runs (feed_id, profile_id, reason, requested_by) "
                                "VALUES (:f, :p, 'requested', 'dev-glossary-owner')"), {"f": feed, "p": profile})
    with pytest.raises(DBAPIError, match="migration 0016 cannot be downgraded"):
        command.downgrade(config, "0015")


def test_0016_downgrade_restores_the_0015_guards(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0016")
    command.downgrade(config, "0015")
    with engine.connect() as connection:
        body = connection.execute(text(
            "SELECT prosrc FROM pg_proc WHERE proname = 'amaze_guard_proposal_change' "
            "AND pronamespace = current_schema()::regnamespace")).scalar_one()
        triggers = set(connection.execute(text(
            "SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE c.relnamespace = current_schema()::regnamespace")).scalars())
    assert "never changes again" not in body and "only status and decided_at change" in body
    assert not {"trg_proposals_no_truncate", "trg_glossary_elements_b_option", "trg_mappings_b_matches_proposal"} & triggers
    assert "glossary_runs" not in set(inspect(engine).get_table_names())
    command.upgrade(config, "0016")


def test_0017_downgrade_restores_the_0016_guards(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)

    def guards():
        with engine.connect() as connection:
            bodies = dict(connection.execute(text(
                "SELECT proname, prosrc FROM pg_proc WHERE pronamespace = current_schema()::regnamespace "
                "AND proname IN ('amaze_require_glossary_option', 'amaze_guard_glossary_run')")).all())
            check = connection.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_proposals_names_a_column' "
                "AND connamespace = current_schema()::regnamespace")).scalar_one()
        return ("already has the alias" in bodies["amaze_require_glossary_option"],
                "is not a profile of feed" in bodies["amaze_guard_glossary_run"], "feed_id IS NOT NULL" in check)

    command.upgrade(config, "0017")
    assert guards() == (True, True, True)
    command.downgrade(config, "0016")
    assert guards() == (False, False, False)
    command.upgrade(config, "0017")
    assert guards() == (True, True, True)


def _a_log_and_a_feed(connection):
    log = connection.execute(text(
        "INSERT INTO proposal_log (agent_name, provider, model, model_version, prompt_id, prompt_version, "
        "input_ref, output, latency_ms) VALUES ('A', 'test', 'test', '0', 'p', 'v1', 'test://x', '{}', 0) "
        "RETURNING id")).scalar_one()
    feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_a', 'A') RETURNING id")).scalar_one()
    return log, feed


@pytest.mark.parametrize("case", ["a load", "a rule proposal", "a review_summary proposal"])
def test_0018_downgrade_refuses_when_phase_6_rows_exist(scratch_schema, case):
    """0017 has no purpose column, no loaded status and no rule or summary guard: the downgrade stops instead
    of failing half-way. Every row of the new tables hangs on a load or a rule/review_summary proposal."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0018")
    with engine.begin() as connection:
        log, feed = _a_log_and_a_feed(connection)
        if case == "a load":
            connection.execute(text("INSERT INTO loads (feed_id, file_ref, purpose) "
                                    "VALUES (:f, 'raw/a.csv', 'go_live_test')"), {"f": feed})
        else:
            kind, roles, payload = (("rule", "'data_steward', 'checker'", '{"rule_key": "k", "sql": "SELECT 1"}')
                                    if case == "a rule proposal" else ("review_summary", "'data_owner'", "{}"))
            connection.execute(text(
                f"INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id) "
                f"VALUES (:l, '{kind}', CAST(:p AS jsonb), 'A2', ARRAY[{roles}], :f)"),
                {"l": log, "p": payload, "f": feed})
    with pytest.raises(DBAPIError, match="migration 0018 cannot be downgraded"):
        command.downgrade(config, "0017")


def test_0018_downgrade_restores_the_0017_schema(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)

    def state():
        with engine.connect() as connection:
            names = lambda sql: set(connection.execute(text(sql)).scalars())  # noqa: E731
            return {
                "tables": set(inspect(engine).get_table_names()),
                "load_columns": {c["name"] for c in inspect(engine).get_columns("loads")},
                "status_check": connection.execute(text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_loads_status' "
                    "AND connamespace = current_schema()::regnamespace")).scalar_one(),
                "triggers": names("SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                  "WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal"),
                "indexes": names("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"),
                "constraints": names("SELECT conname FROM pg_constraint "
                                     "WHERE connamespace = current_schema()::regnamespace"),
                "functions": names("SELECT proname FROM pg_proc "
                                   "WHERE pronamespace = current_schema()::regnamespace"),
            }

    new_columns = {"purpose", "fetch_id", "go_live_id", "finished_at", "failed_stage", "failure"}
    new_triggers = {"trg_rules_b_matches_proposal", "trg_loads_a_status", "trg_feed_go_lives_b_guard",
                    "trg_load_stages_b_order", "trg_standard_records_b_load"}
    new_indexes = {"uq_proposals_one_pending_rule_per_feed_key", "uq_proposals_one_pending_review_summary_per_feed",
                   "uq_rules_proposal_id", "uq_loads_one_received_per_feed"}
    new_constraints = {"ck_proposals_names_a_rule", "ck_loads_purpose_fits"}
    new_functions = {"amaze_require_rule_matches_proposal", "amaze_guard_feed_go_live", "amaze_guard_load_status",
                     "amaze_guard_load_stage", "amaze_guard_standard_record"}

    command.upgrade(config, "0018")
    up = state()
    assert PHASE_6_TABLES <= up["tables"] and new_columns <= up["load_columns"] and "'loaded'" in up["status_check"]
    assert new_triggers <= up["triggers"] and new_indexes <= up["indexes"] and new_constraints <= up["constraints"]
    assert new_functions <= up["functions"]
    command.downgrade(config, "0017")
    down = state()
    assert not PHASE_6_TABLES & down["tables"] and not new_columns & down["load_columns"]
    assert "'loaded'" not in down["status_check"]
    assert not new_triggers & down["triggers"] and not new_indexes & down["indexes"]
    assert not new_constraints & down["constraints"] and not new_functions & down["functions"]
    command.upgrade(config, "0018")
    assert state() == up


@pytest.mark.parametrize("case", ["a certification", "a product with a feed", "a load with an arrival",
                                  "a quarantined load", "an abandoned load", "a structure_change run"])
def test_0019_downgrade_refuses_when_phase_7_rows_exist(scratch_schema, case):
    """0018 has no arrival field, no certification, no product feed, no quarantined or abandoned status and no
    structure_change reason: the downgrade stops instead of failing half-way. The rows are written with the
    user triggers off, since the guards of 0019 would refuse most of them without the chain that makes them."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0019")
    load_sql = "INSERT INTO loads (feed_id, file_ref, purpose{c}) VALUES (:f, 'raw/a.csv', 'go_live_test'{v}) RETURNING id"
    with engine.begin() as connection:
        _, feed = _a_log_and_a_feed(connection)
        for table in ("loads", "load_certifications", "products", "glossary_runs"):
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        if case == "a certification":
            load = connection.execute(text(load_sql.format(c="", v="")), {"f": feed}).scalar_one()
            connection.execute(text(
                'INSERT INTO load_certifications (load_id, feed_id, "rows", flagged_rows, rule_counts, trust_score, '
                "threshold, outcome) VALUES (:l, :f, 1, 0, '{}', 100.0, 90.0, 'released')"), {"l": load, "f": feed})
        elif case == "a product with a feed":
            connection.execute(text("INSERT INTO products (code, name, domain, owner_id, visibility, feed_id) "
                                    "VALUES ('syn_x', 'X', 'pricing', 'dev-data-owner', 'open', :f)"), {"f": feed})
        elif case == "a load with an arrival":
            connection.execute(text(load_sql.format(c=", content_sha256", v=", repeat('a', 64)")), {"f": feed})
        elif case in ("a quarantined load", "an abandoned load"):
            status = "quarantined" if case == "a quarantined load" else "abandoned"
            connection.execute(text(load_sql.format(c=", status", v=f", '{status}'")), {"f": feed})
        else:
            fetch = connection.execute(text("INSERT INTO source_fetches (feed_id, outcome, blob_ref, size_bytes) "
                                            "VALUES (:f, 'fetched', 'raw/a.csv', 1) RETURNING id"), {"f": feed}).scalar_one()
            profile = connection.execute(text(
                "INSERT INTO feed_profiles (feed_id, version, fetch_id, outcome, row_count, columns, coverage, spec, "
                "detail, engine, profiled_by) VALUES (:f, 1, :x, 'spec_only_low_confidence', 0, '[]', '[]', '{}', "
                "'No data rows.', 'duckdb', 'b') RETURNING id"), {"f": feed, "x": fetch}).scalar_one()
            connection.execute(text("INSERT INTO glossary_runs (feed_id, profile_id, reason, requested_by) "
                                    "VALUES (:f, :p, 'structure_change', 'step_12')"), {"f": feed, "p": profile})
    with pytest.raises(DBAPIError, match="migration 0019 cannot be downgraded"):
        command.downgrade(config, "0018")


def test_0019_downgrade_restores_the_0018_schema(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)

    def state():
        with engine.connect() as connection:
            names = lambda sql: set(connection.execute(text(sql)).scalars())  # noqa: E731
            definition = lambda name: connection.execute(text(  # noqa: E731
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n "
                "AND connamespace = current_schema()::regnamespace"), {"n": name}).scalar_one()
            return {
                "tables": set(inspect(engine).get_table_names()),
                "load_columns": {c["name"] for c in inspect(engine).get_columns("loads")},
                "product_columns": {c["name"] for c in inspect(engine).get_columns("products")},
                "status_check": definition("ck_loads_status"),
                "reason_check": definition("ck_glossary_runs_reason"),
                "status_guard": connection.execute(text(
                    "SELECT prosrc FROM pg_proc WHERE proname = 'amaze_guard_load_status' "
                    "AND pronamespace = current_schema()::regnamespace")).scalar_one(),
                "triggers": names("SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                  "WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal"),
                "indexes": names("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"),
                "constraints": names("SELECT conname FROM pg_constraint "
                                     "WHERE connamespace = current_schema()::regnamespace"),
                "functions": names("SELECT proname FROM pg_proc "
                                   "WHERE pronamespace = current_schema()::regnamespace"),
            }

    new_load_columns = {"content_sha256", "arrival_outcome", "arrival_detail", "arrival_profile_id"}
    new_triggers = {"trg_loads_b_arrival", "trg_load_certifications_b_guard", "trg_load_certifications_append_only",
                    "trg_load_certifications_no_truncate", "trg_products_b_feed"}
    new_constraints = {"ck_loads_content_sha256", "ck_loads_arrival_outcome", "ck_load_certifications_outcome",
                       "ck_load_certifications_counts", "ck_load_certifications_score",
                       "uq_load_certifications_load_id"}
    new_functions = {"amaze_guard_load_arrival", "amaze_guard_load_certification", "amaze_guard_product_feed"}

    command.upgrade(config, "0019")
    up = state()
    assert PHASE_7_TABLES <= up["tables"] and new_load_columns <= up["load_columns"] and "feed_id" in up["product_columns"]
    assert "'quarantined'" in up["status_check"] and "'abandoned'" in up["status_check"]
    assert "'structure_change'" in up["reason_check"] and "quarantined" in up["status_guard"]
    assert new_triggers <= up["triggers"] and "uq_products_feed_id" in up["indexes"]
    assert new_constraints <= up["constraints"] and new_functions <= up["functions"]
    command.downgrade(config, "0018")
    down = state()
    assert not PHASE_7_TABLES & down["tables"] and not new_load_columns & down["load_columns"]
    assert "feed_id" not in down["product_columns"]
    assert "'quarantined'" not in down["status_check"] and "'structure_change'" not in down["reason_check"]
    assert "quarantined" not in down["status_guard"] and "moves only to loaded or failed_rolled_back" in down["status_guard"]
    assert not new_triggers & down["triggers"] and "uq_products_feed_id" not in down["indexes"]
    assert not new_constraints & down["constraints"] and not new_functions & down["functions"]
    command.upgrade(config, "0019")
    assert state() == up


def _0020_state(engine):
    with engine.connect() as connection:
        names = lambda sql: set(connection.execute(text(sql)).scalars())  # noqa: E731
        return {
            "tables": set(inspect(engine).get_table_names()),
            "triggers": names("SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                              "WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal"),
            "constraints": names("SELECT conname FROM pg_constraint "
                                 "WHERE connamespace = current_schema()::regnamespace"),
            "functions": names("SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace"),
        }


def test_0020_downgrade_restores_the_same_approver_constraint(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    new_triggers = {"trg_approvals_four_eyes", "trg_amaze_settings_append_only", "trg_amaze_settings_no_truncate"}
    new_functions = {"amaze_four_eyes", "amaze_approvals_four_eyes"}
    command.upgrade(config, "0020")
    up = _0020_state(engine)
    assert {"amaze_settings"} <= up["tables"] and new_triggers <= up["triggers"] and new_functions <= up["functions"]
    assert "uq_approvals_proposal_id_decided_by" not in up["constraints"]
    assert "uq_approvals_proposal_id_step" in up["constraints"]  # the other guard stays
    command.downgrade(config, "0019")
    down = _0020_state(engine)
    assert not {"amaze_settings"} & down["tables"] and not new_triggers & down["triggers"]
    assert not new_functions & down["functions"] and "uq_approvals_proposal_id_decided_by" in down["constraints"]
    command.upgrade(config, "0020")
    assert _0020_state(engine) == up


def test_0020_downgrade_refuses_when_one_person_decided_two_steps(scratch_schema):
    """0019 has the unique constraint (proposal, person): the downgrade stops, naming 0020, instead of failing
    half-way, when a false setting let one person decide two steps."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0020")
    with engine.begin() as connection:
        log, _ = _a_log_and_a_feed(connection)
        proposal = connection.execute(text(
            "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles) "
            "VALUES (:l, 'scope', '{}', 'A2', ARRAY['data_steward', 'checker']) RETURNING id"), {"l": log}).scalar_one()
        connection.execute(text("INSERT INTO amaze_settings (version, require_four_eyes, set_by, reason) "
                                "VALUES (1, false, 'p', 'r')"))
        for step, role in ((1, "data_steward"), (2, "checker")):
            connection.execute(text("INSERT INTO approvals (proposal_id, step, role, decided_by, decision) "
                                    "VALUES (:p, :s, :r, 'dev-operator', 'approved')"),
                               {"p": proposal, "s": step, "r": role})
    with pytest.raises(DBAPIError, match="migration 0020 cannot be downgraded"):
        command.downgrade(config, "0019")


def _0021_state(engine):
    with engine.connect() as connection:
        names = lambda sql: set(connection.execute(text(sql)).scalars())  # noqa: E731
        return {
            "tables": set(inspect(engine).get_table_names()),
            "connector_check": connection.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_feeds_connector' "
                "AND connamespace = current_schema()::regnamespace")).scalar_one(),
            "triggers": names("SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                              "WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal"),
            "constraints": names("SELECT conname FROM pg_constraint "
                                 "WHERE connamespace = current_schema()::regnamespace"),
            "functions": names("SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace"),
        }


def test_0021_downgrade_restores_the_0020_schema(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    new_triggers = {"trg_upload_sources_append_only", "trg_upload_sources_no_truncate", "trg_upload_sources_b_guard"}
    new_constraints = {"pk_upload_sources", "uq_upload_sources_code", "uq_upload_sources_feed_id",
                       "fk_upload_sources_feed_id_feeds", "ck_upload_sources_code_format",
                       "ck_upload_sources_intake_options", "ck_upload_sources_manifest"}
    command.upgrade(config, "0021")
    up = _0021_state(engine)
    assert "upload_sources" in up["tables"] and "'dropzone'" in up["connector_check"]
    assert new_triggers <= up["triggers"] and new_constraints <= up["constraints"]
    assert "amaze_guard_upload_source" in up["functions"]
    command.downgrade(config, "0020")
    down = _0021_state(engine)
    assert "upload_sources" not in down["tables"] and "'dropzone'" not in down["connector_check"]
    assert "'local_file'" in down["connector_check"] and "'http'" in down["connector_check"]
    assert not new_triggers & down["triggers"] and not new_constraints & down["constraints"]
    assert "amaze_guard_upload_source" not in down["functions"]
    command.upgrade(config, "0021")
    assert _0021_state(engine) == up


@pytest.mark.parametrize("case", ["an upload source", "a dropzone feed"])
def test_0021_downgrade_refuses_when_an_upload_exists(scratch_schema, case):
    """0020 has no upload_sources and its connector check refuses dropzone: the downgrade stops, naming 0021."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0021")
    with engine.begin() as connection:
        feed = connection.execute(text(
            "INSERT INTO feeds (code, name, source_code, connector, source_ref) "
            "VALUES ('upload_a', 'A', 'upl_upload_a', 'dropzone', 'dropzone/upload_a') RETURNING id")).scalar_one()
        if case == "an upload source":
            connection.execute(text(
                "INSERT INTO upload_sources (code, feed_id, name, provider, description, licence, permitted_use, "
                "redistribution, original_name, original_ref, manifest_ref, manifest, intake_options, created_by) "
                "VALUES ('upl_upload_a', :f, 'A', 'P', 'D', 'L', 'U', 'R', 'a.csv', 'uploads/u/a.csv', 'raw/m.json', "
                "'{}', '{\"sheet\": null, \"header_row\": 1}', 'p')"), {"f": feed})
    with pytest.raises(DBAPIError, match="migration 0021 cannot be downgraded"):
        command.downgrade(config, "0020")


def _kind_check(connection):
    return connection.execute(text(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_proposals_kind' "
        "AND connamespace = current_schema()::regnamespace")).scalar_one()


_EXTRACTED = ("INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles) "
              "VALUES (:l, 'extracted_table', '{}', 'A2', ARRAY['backend_team'])")


def test_0022_adds_the_extracted_table_kind_and_downgrade_restores_the_0021_list(scratch_schema):
    """The new kind needs no feed (the feed is made at confirm); the 0021 list refuses it."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0021")
    with engine.connect() as connection:
        assert "extracted_table" not in _kind_check(connection)
    command.upgrade(config, "0022")
    with engine.connect() as connection:
        transaction = connection.begin()
        assert "extracted_table" in _kind_check(connection)
        log, _ = _a_log_and_a_feed(connection)
        connection.execute(text(_EXTRACTED), {"l": log})  # no feed, no requirement
        transaction.rollback()  # the downgrade below refuses while such a proposal exists
    command.downgrade(config, "0021")
    with engine.connect() as connection:
        assert "extracted_table" not in _kind_check(connection) and "'review_summary'" in _kind_check(connection)


def test_0022_downgrade_refuses_while_an_extracted_table_proposal_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0022")
    with engine.begin() as connection:
        log, _ = _a_log_and_a_feed(connection)
        connection.execute(text(_EXTRACTED), {"l": log})
    with pytest.raises(DBAPIError, match="migration 0022 cannot be downgraded"):
        command.downgrade(config, "0021")


def _0023_state(engine):
    with engine.connect() as connection:
        names = lambda sql: set(connection.execute(text(sql)).scalars())  # noqa: E731
        return {
            "tables": set(inspect(engine).get_table_names()),
            "go_live_columns": {c["name"] for c in inspect(engine).get_columns("feed_go_lives")},
            "kind_check": _kind_check(connection),
            "go_live_guard": connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_guard_feed_go_live' "
                "AND p.pronamespace = current_schema()::regnamespace")).scalar_one(),
            "triggers": names("SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                              "WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal"),
            "indexes": names("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"),
            "constraints": names("SELECT conname FROM pg_constraint WHERE connamespace = current_schema()::regnamespace"),
            "functions": names("SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace"),
        }


def test_0023_downgrade_restores_the_0022_schema(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    new_tables = {"transformations", "feed_key_policies"}
    new_functions = {"amaze_valid_transform_steps", "amaze_valid_key_columns",
                     "amaze_require_transformation_matches_proposal", "amaze_guard_feed_key_policy"}
    new_triggers = {"trg_transformations_approved_proposal", "trg_transformations_b_matches_proposal",
                    "trg_transformations_append_only", "trg_transformations_no_truncate",
                    "trg_feed_key_policies_b_guard", "trg_feed_key_policies_append_only",
                    "trg_feed_key_policies_no_truncate"}
    new_indexes = {"uq_proposals_one_pending_transformation_per_feed_column", "uq_transformations_proposal_id"}
    command.upgrade(config, "0023")
    up = _0023_state(engine)
    assert new_tables <= up["tables"] and "transformation_ids" in up["go_live_columns"]
    assert "'transformation'" in up["kind_check"] and "transformation_ids" in up["go_live_guard"]
    assert new_functions <= up["functions"] and new_triggers <= up["triggers"] and new_indexes <= up["indexes"]
    assert "ck_proposals_names_a_transformation" in up["constraints"]
    command.downgrade(config, "0022")
    down = _0023_state(engine)
    assert not new_tables & down["tables"] and "transformation_ids" not in down["go_live_columns"]
    assert "'transformation'" not in down["kind_check"] and "'extracted_table'" in down["kind_check"]
    assert "transformation_ids" not in down["go_live_guard"] and "rule_ids are not those" in down["go_live_guard"]
    assert not new_functions & down["functions"] and not new_triggers & down["triggers"]
    assert not new_indexes & down["indexes"] and "ck_proposals_names_a_transformation" not in down["constraints"]
    command.upgrade(config, "0023")
    assert _0023_state(engine) == up


def test_0023_downgrade_refuses_while_a_transformation_proposal_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0023")
    with engine.begin() as connection:
        log, feed = _a_log_and_a_feed(connection)
        connection.execute(text(
            "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id) "
            "VALUES (:l, 'transformation', '{\"source_field\": \"px\", \"steps\": []}', 'A2', "
            "ARRAY['data_steward'], :f)"), {"l": log, "f": feed})
    with pytest.raises(DBAPIError, match="migration 0023 cannot be downgraded"):
        command.downgrade(config, "0022")


def _0024_state(engine):
    with engine.connect() as connection:
        names = lambda sql: set(connection.execute(text(sql)).scalars())  # noqa: E731
        return {
            "tables": set(inspect(engine).get_table_names()),
            "proposal_columns": {c["name"] for c in inspect(engine).get_columns("proposals")},
            "status_check": connection.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_proposals_status' "
                "AND connamespace = current_schema()::regnamespace")).scalar_one(),
            "proposal_guard": connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_guard_proposal_change' "
                "AND p.pronamespace = current_schema()::regnamespace")).scalar_one(),
            "triggers": names("SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                              "WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal"),
            "indexes": names("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"),
            "constraints": names("SELECT conname FROM pg_constraint WHERE connamespace = current_schema()::regnamespace"),
            "functions": names("SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace"),
        }


def test_0024_downgrade_restores_the_0023_schema(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    new_tables = {"onboarding_sessions", "onboarding_events", "onboarding_jobs"}
    new_functions = {"amaze_edit_proposal", "amaze_guard_proposal_edit", "amaze_require_edit_of_superseded",
                     "amaze_refuse_superseded_approval", "amaze_valid_step_states", "amaze_guard_onboarding_session",
                     "amaze_guard_onboarding_job"}
    new_triggers = {"trg_proposals_edit", "trg_proposals_superseded_has_an_edit", "trg_approvals_not_superseded",
                    "trg_onboarding_sessions_a_guard", "trg_onboarding_sessions_no_truncate",
                    "trg_onboarding_events_append_only", "trg_onboarding_events_no_truncate",
                    "trg_onboarding_jobs_a_guard", "trg_onboarding_jobs_no_truncate"}
    new_indexes = {"uq_proposals_edited_from", "uq_onboarding_jobs_one_active_per_session"}
    new_constraints = {"ck_proposals_edited_by", "ck_proposals_edited_from_and_by_together",
                       "fk_proposals_edited_from_proposals"}
    command.upgrade(config, "0023")
    before = _0024_state(engine)
    command.upgrade(config, "0024")
    up = _0024_state(engine)
    assert new_tables <= up["tables"] and {"edited_from", "edited_by"} <= up["proposal_columns"]
    assert "'superseded'" in up["status_check"] and "superseded" in up["proposal_guard"]
    assert new_functions <= up["functions"] and new_triggers <= up["triggers"] and new_indexes <= up["indexes"]
    assert new_constraints <= up["constraints"]
    command.downgrade(config, "0023")
    down = _0024_state(engine)
    assert down == before
    assert not new_tables & down["tables"] and "'superseded'" not in down["status_check"]
    assert "moves only to approved or rejected" in down["proposal_guard"]
    command.upgrade(config, "0024")
    assert _0024_state(engine) == up


@pytest.mark.parametrize("case", ["a superseded proposal", "a session"])
def test_0024_downgrade_refuses_while_an_edit_or_a_session_exists(scratch_schema, case):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0024")
    with engine.begin() as connection:
        log, feed = _a_log_and_a_feed(connection)
        if case == "a session":
            states = ", ".join(f'"{step}": "waiting"' for step in (
                "upload", "profile", "glossary", "mapping", "transformations", "rules", "go_live", "first_load",
                "product_ready"))
            connection.execute(text(
                "INSERT INTO onboarding_sessions (feed_id, current_step, step_states, created_by) "
                "VALUES (:f, 'profile', CAST(:s AS jsonb), 'dev-operator')"), {"f": feed, "s": "{" + states + "}"})
        else:
            old = connection.execute(text(
                "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id) "
                "VALUES (:l, 'mapping', '{\"source_field\": \"px\", \"candidates\": [\"a\", \"b\"]}', 'A2', "
                "ARRAY['data_steward'], :f) RETURNING id"), {"l": log, "f": feed}).scalar_one()
            connection.execute(text("SELECT amaze_edit_proposal(:o, "
                                    "'{\"source_field\": \"px\", \"candidates\": [\"a\", \"b\"], \"recommended\": \"a\"}', 'x')"),
                               {"o": old})
    with pytest.raises(DBAPIError, match="migration 0024 cannot be downgraded"):
        command.downgrade(config, "0023")


def _0025_state(engine):
    with engine.connect() as connection:
        return {
            "glossary_columns": {c["name"] for c in inspect(engine).get_columns("glossary_elements")},
            "constraints": set(connection.execute(text(
                "SELECT conname FROM pg_constraint WHERE connamespace = current_schema()::regnamespace")).scalars()),
            "option_guard": connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_require_glossary_option' "
                "AND p.pronamespace = current_schema()::regnamespace")).scalar_one(),
        }


def test_0025_downgrade_restores_the_0024_schema(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0024")
    before = _0025_state(engine)
    command.upgrade(config, "0025")
    up = _0025_state(engine)
    assert "unit" in up["glossary_columns"] and "ck_glossary_elements_unit" in up["constraints"]
    assert "'unit'" in up["option_guard"] and "'unit'" not in before["option_guard"]
    command.downgrade(config, "0024")
    assert _0025_state(engine) == before
    command.upgrade(config, "0025")
    assert _0025_state(engine) == up


def test_0025_downgrade_refuses_while_an_element_has_a_unit(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0025")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO glossary_elements (key, version, name, domain, data_type, definition, aliases, unit, created_by) "
            "VALUES ('probe_ratio', 1, 'Probe ratio', 'estimates', 'decimal', 'Synthetic.', '{}', 'times', 'seed')"))
    with pytest.raises(DBAPIError, match="migration 0025 cannot be downgraded"):
        command.downgrade(config, "0024")


def _0026_state(engine):
    with engine.connect() as connection:
        return {name: connection.execute(text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = :n "
            "AND p.pronamespace = current_schema()::regnamespace"), {"n": name}).scalar_one()
            for name in ("amaze_guard_feed_registration", "amaze_refuse_second_registration")}


def test_0026_downgrade_restores_the_0015_registration_guards(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0025")
    before = _0026_state(engine)
    command.upgrade(config, "0026")
    up = _0026_state(engine)
    assert up != before and "visibility" in up["amaze_guard_feed_registration"]
    assert "visibility" not in before["amaze_guard_feed_registration"]
    command.downgrade(config, "0025")
    assert _0026_state(engine) == before
    command.upgrade(config, "0026")
    assert _0026_state(engine) == up


GUARDS_0027 = ("amaze_refuse_update_delete", "amaze_guard_glossary_run", "amaze_guard_onboarding_job",
               "amaze_guard_onboarding_session", "amaze_guard_proposal_change", "amaze_guard_feed_stage")


def _0027_state(engine):
    with engine.connect() as connection:
        functions = {name: connection.execute(text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = :n "
            "AND p.pronamespace = current_schema()::regnamespace"), {"n": name}).scalar_one()
            for name in GUARDS_0027}
        return {
            "functions": functions,
            "tables": set(inspect(connection).get_table_names()),
            "other_functions": set(connection.execute(text(
                "SELECT proname FROM pg_proc WHERE proname IN ('amaze_delete_feed', 'amaze_may_delete') "
                "AND pronamespace = current_schema()::regnamespace")).scalars()),
            "feed_checks": sorted(connection.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'feeds'::regclass "
                "AND contype = 'c' AND conname LIKE 'ck_feeds_%'")).scalars()),
            "proposals_feed_fk": connection.execute(text(
                "SELECT count(*) FROM pg_constraint WHERE conname = 'fk_proposals_feed_id_feeds' "
                "AND connamespace = current_schema()::regnamespace")).scalar_one(),
        }


def test_0027_adds_pause_delete_and_the_guards_that_let_one_feed_be_deleted(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0026")
    before = _0027_state(engine)
    command.upgrade(config, "0027")
    up = _0027_state(engine)
    assert {"feed_status_events", "feed_deletions"} <= up["tables"] and not {"feed_status_events", "feed_deletions"} & before["tables"]
    assert up["other_functions"] == {"amaze_delete_feed", "amaze_may_delete"} and before["other_functions"] == set()
    assert all("amaze_may_delete" in up["functions"][name] for name in GUARDS_0027[:5])
    assert all("amaze_may_delete" not in before["functions"][name] for name in GUARDS_0027[:5])
    assert "paused" in up["functions"]["amaze_guard_feed_stage"] and "paused" not in before["functions"]["amaze_guard_feed_stage"]
    assert any("paused" in c and "candidate" in c for c in up["feed_checks"])
    assert up["proposals_feed_fk"] == 0 and before["proposals_feed_fk"] == 1  # kept proposals keep their feed id only


def test_0027_downgrade_restores_the_0026_schema_and_upgrades_again(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0026")
    before = _0027_state(engine)
    command.upgrade(config, "0027")
    up = _0027_state(engine)
    command.downgrade(config, "0026")
    assert _0027_state(engine) == before
    command.upgrade(config, "0027")
    assert _0027_state(engine) == up


def test_0027_downgrade_refuses_while_a_feed_is_paused_or_a_deletion_is_recorded(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0027")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO feed_deletions (feed_id, code, name, \"by\", reason, rows_deleted) "
            "VALUES (gen_random_uuid(), 'syn_gone', 'Gone', 'dev-operator', 'Synthetic.', '{}'::jsonb)"))
    with pytest.raises(DBAPIError, match="migration 0027 cannot be downgraded"):
        command.downgrade(config, "0026")


def test_0014_downgrade_restores_0013_when_there_are_no_phase_4_rows(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0014")
    command.downgrade(config, "0013")
    assert not PHASE_4_TABLES & set(inspect(engine).get_table_names())


def test_0015_downgrade_restores_the_0014_guards(scratch_schema):
    """0015 only replaces or adds guards, so it downgrades with rows in place."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0015")
    command.downgrade(config, "0014")
    with engine.connect() as connection:
        triggers = connection.execute(text(
            "SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE c.relnamespace = current_schema()::regnamespace AND tgname LIKE 'trg_feed_registrations_%' "
            "ORDER BY tgname")).scalars().all()
        stage = connection.execute(text(
            "SELECT prosrc FROM pg_proc WHERE proname = 'amaze_guard_feed_stage' "
            "AND pronamespace = current_schema()::regnamespace")).scalar_one()
    assert "trg_feed_registrations_c_once" not in triggers
    assert "is not the latest sign-off" not in stage
    command.upgrade(config, "0015")


def test_0008_keeps_existing_requirements(migrated_engine, test_database_url):
    """The status constraint is replaced, not the table: a defined requirement survives 0007 -> 0008."""
    config = alembic_config(test_database_url)
    row_id = uuid.uuid4()
    try:
        command.downgrade(config, "0007")
        with migrated_engine.begin() as connection:
            connection.execute(text("INSERT INTO requirements (id, requester_id, title) VALUES (:id, 'dev-requester', 'T')"),
                               {"id": row_id})
        command.upgrade(config, "0008")
        with migrated_engine.connect() as connection:
            status = connection.execute(text("SELECT status FROM requirements WHERE id = :id"), {"id": row_id}).scalar()
        assert status == "defined"
    finally:
        with migrated_engine.begin() as connection:
            connection.execute(text("DELETE FROM requirements WHERE id = :id"), {"id": row_id})
        command.upgrade(config, "head")


# ---------------------------------------------------------------- 0028 (phase 7.12, T7): manual items

GUARDS_0028 = ("amaze_guard_proposal_edit", "amaze_edit_proposal", "amaze_require_mapping_matches_proposal",
               "amaze_delete_feed")


def _0028_state(engine):
    with engine.connect() as connection:
        return {
            "functions": {name: connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = :n "
                "AND p.pronamespace = current_schema()::regnamespace"), {"n": name}).scalar_one()
                for name in GUARDS_0028},
            "columns": sorted(c["name"] for c in inspect(connection).get_columns("proposals")),
            "log_nullable": [c["nullable"] for c in inspect(connection).get_columns("proposals")
                             if c["name"] == "proposal_log_id"],
            "view": connection.execute(text("SELECT pg_get_viewdef('proposal_audit'::regclass)")).scalar_one(),
            "events": connection.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_onboarding_events_event' "
                "AND connamespace = current_schema()::regnamespace")).scalar_one(),
        }


def test_0028_makes_a_proposal_agent_or_manual_and_downgrade_restores_0027(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0027")
    before = _0028_state(engine)
    command.upgrade(config, "0028")
    up = _0028_state(engine)
    assert {"origin", "author"} <= set(up["columns"]) and not {"origin", "author"} & set(before["columns"])
    assert up["log_nullable"] == [True] and before["log_nullable"] == [False]
    assert "item_added" in up["events"] and "item_added" not in before["events"]
    assert "LEFT JOIN" in up["view"].upper() and "LEFT JOIN" not in before["view"].upper()
    assert "p_origin" in up["functions"]["amaze_require_mapping_matches_proposal"]
    assert "a manual item has no logged call" in up["functions"]["amaze_delete_feed"]
    assert "a manual item has no logged call" not in before["functions"]["amaze_delete_feed"]
    command.downgrade(config, "0027")
    assert _0028_state(engine) == before
    command.upgrade(config, "0028")
    assert _0028_state(engine) == up


def test_0028_downgrade_refuses_while_a_manual_item_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0028")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_a', 'A') RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id, origin, "
            "author) VALUES (NULL, 'rule', CAST(:p AS jsonb), 'A1', ARRAY['data_steward', 'checker'], :feed, "
            "'manual', 'dev-operator')"),
            {"feed": feed,
             "p": '{"rule_key": "r", "sql": "SELECT 1", "description": "d", "backtest": {"status": "not_back_tested"}}'})
    with pytest.raises(DBAPIError, match="migration 0028 cannot be downgraded"):
        command.downgrade(config, "0027")


# ---------------------------------------------------------------- 0030 (phase 7.12, T3): code versions


def _0030_state(engine):
    with engine.connect() as connection:
        return {
            "tables": set(inspect(connection).get_table_names()),
            "go_live_columns": sorted(c["name"] for c in inspect(connection).get_columns("feed_go_lives")),
            "delete_function": connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_delete_feed' "
                "AND p.pronamespace = current_schema()::regnamespace")).scalar_one(),
            "functions": set(connection.execute(text(
                "SELECT proname FROM pg_proc WHERE proname IN ('amaze_guard_code_version', "
                "'amaze_go_live_pins_code_version') AND pronamespace = current_schema()::regnamespace")).scalars()),
        }


def test_0030_adds_code_versions_and_downgrade_restores_0029(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0029")
    before = _0030_state(engine)
    command.upgrade(config, "0030")
    up = _0030_state(engine)
    assert "code_versions" in up["tables"] and "code_versions" not in before["tables"]
    assert "code_version_id" in up["go_live_columns"] and "code_version_id" not in before["go_live_columns"]
    assert "DELETE FROM code_versions" in up["delete_function"] and "code_versions" not in before["delete_function"]
    assert up["functions"] == {"amaze_guard_code_version", "amaze_go_live_pins_code_version"} and not before["functions"]
    command.downgrade(config, "0029")
    assert _0030_state(engine) == before
    command.upgrade(config, "0030")
    assert _0030_state(engine) == up


def _0032_state(engine):
    with engine.connect() as connection:
        def function(name: str) -> str | None:
            return connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = :n "
                "AND p.pronamespace = current_schema()::regnamespace"), {"n": name}).scalar_one_or_none()

        return {
            "tables": set(inspect(connection).get_table_names()),
            "session_columns": sorted(c["name"] for c in inspect(connection).get_columns("onboarding_sessions")),
            "delete_function": function("amaze_delete_feed"),
            "session_guard": function("amaze_guard_onboarding_session"),
            "events": _check_definition(connection, "onboarding_events", "ck_onboarding_events_event"),
            "functions": {n for n in ("amaze_guard_proposal_base", "amaze_require_bases_approved") if function(n)},
        }


def _check_definition(connection, table: str, name: str) -> str:
    return connection.execute(text(
        "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c WHERE c.conname = :n AND c.conrelid = CAST(:t AS regclass)"),
        {"n": name, "t": table}).scalar_one()


def test_0032_adds_the_chain_of_drafts_and_downgrade_restores_0031(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0031")
    before = _0032_state(engine)
    command.upgrade(config, "0032")
    up = _0032_state(engine)
    assert "proposal_bases" in up["tables"] and "proposal_bases" not in before["tables"]
    assert "run_mode" in up["session_columns"] and "run_mode" not in before["session_columns"]
    assert "DELETE FROM proposal_bases" in up["delete_function"] and "proposal_bases" not in before["delete_function"]
    assert "run_mode" in up["session_guard"] and "run_mode" not in before["session_guard"]
    assert "chain_started" in up["events"] and "chain_started" not in before["events"]
    assert up["functions"] == {"amaze_guard_proposal_base", "amaze_require_bases_approved"} and not before["functions"]
    command.downgrade(config, "0031")
    assert _0032_state(engine) == before
    command.upgrade(config, "0032")
    assert _0032_state(engine) == up


def test_0032_downgrade_refuses_while_a_chain_session_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0032")
    with engine.begin() as connection:
        feed = connection.execute(text(
            "INSERT INTO feeds (code, name, source_code, connector, source_ref) "
            "VALUES ('syn_chain_mig', 'Chain', 'syn_chain_mig', 'local_file', 'files/x.csv') RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO onboarding_sessions (feed_id, current_step, step_states, created_by, run_mode) VALUES "
            "(:f, 'profile', CAST(:s AS jsonb), 'dev-operator', 'chain')"),
            {"f": feed, "s": '{"upload": "done", "profile": "waiting", "glossary": "waiting", "mapping": "waiting", '
                             '"transformations": "waiting", "rules": "waiting", "go_live": "waiting", '
                             '"first_load": "waiting", "product_ready": "waiting"}'})
    with pytest.raises(DBAPIError, match="migration 0032"):
        command.downgrade(config, "0031")


def _pattern_function(engine) -> str | None:
    with engine.connect() as connection:
        return connection.execute(text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_value_pattern' "
            "AND p.pronamespace = current_schema()::regnamespace")).scalar_one_or_none()


def test_0033_adds_the_value_pattern_and_downgrade_restores_0032(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0032")
    assert _pattern_function(engine) is None
    command.upgrade(config, "0033")
    up = _pattern_function(engine)
    assert up is not None and "IMMUTABLE" in up
    command.downgrade(config, "0032")
    assert _pattern_function(engine) is None
    command.upgrade(config, "0033")
    assert _pattern_function(engine) == up


def _0034_state(engine):
    with engine.connect() as connection:
        def function(name: str) -> str | None:
            return connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = :n "
                "AND p.pronamespace = current_schema()::regnamespace"), {"n": name}).scalar_one_or_none()

        columns = inspect(connection)
        return {
            "tables": set(columns.get_table_names()),
            "load_columns": sorted(c["name"] for c in columns.get_columns("loads")),
            "record_columns": sorted(c["name"] for c in columns.get_columns("standard_records")),
            "certification_columns": sorted(c["name"] for c in columns.get_columns("load_certifications")),
            "kinds": _check_definition(connection, "proposals", "ck_proposals_kind"),
            "manual": _check_definition(connection, "proposals", "ck_proposals_manual_kinds"),
            "delete_function": function("amaze_delete_feed"),
            "certification_guard": function("amaze_guard_load_certification"),
            "functions": {n for n in ("amaze_guard_exception_resolution", "amaze_guard_waiver_owner",
                                      "amaze_guard_waived_record", "amaze_guard_load_rerun") if function(n)},
        }


def test_0034_adds_exception_fixes_and_downgrade_restores_0033(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0033")
    before = _0034_state(engine)
    command.upgrade(config, "0034")
    up = _0034_state(engine)
    assert "exception_resolutions" in up["tables"] and "exception_resolutions" not in before["tables"]
    assert {"rerun_of_load_id", "rerun_reason"} <= set(up["load_columns"]) - set(before["load_columns"])
    assert "waived" in up["record_columns"] and "waived" not in before["record_columns"]
    assert {"waived_rows", "waived_counts"} <= set(up["certification_columns"])
    assert "exception_fix" in up["kinds"] and "exception_fix" not in before["kinds"]
    assert "exception_fix" in up["manual"] and "exception_fix" not in before["manual"]
    assert "DELETE FROM exception_resolutions" in up["delete_function"]
    assert "n_waived" in up["certification_guard"] and "n_waived" not in before["certification_guard"]
    assert len(up["functions"]) == 4 and not before["functions"]
    command.downgrade(config, "0033")
    assert _0034_state(engine) == before
    command.upgrade(config, "0034")
    assert _0034_state(engine) == up


def test_0034_downgrade_refuses_while_an_exception_fix_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0034")
    with engine.begin() as connection:
        feed = connection.execute(text(
            "INSERT INTO feeds (code, name, source_code, connector, source_ref) "
            "VALUES ('syn_fix_mig', 'Fix', 'syn_fix_mig', 'local_file', 'files/x.csv') RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO proposals (origin, author, kind, payload, autonomy, required_approver_roles, feed_id) VALUES "
            "('manual', 'dev-data-steward', 'exception_fix', CAST(:p AS jsonb), 'A1', ARRAY['data_steward'], :f)"),
            {"f": feed, "p": '{"load_id": "x", "rule_key": "r", "element_keys": [], "pattern": "(row)", '
                                    '"group_key": "g", "action": "refer", "reason": "Ask the provider."}'})
    with pytest.raises(DBAPIError, match="migration 0034"):
        command.downgrade(config, "0033")


def _0035_state(engine):
    with engine.connect() as connection:
        guard = connection.execute(text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_guard_load_rerun' "
            "AND p.pronamespace = current_schema()::regnamespace")).scalar_one()
        return {"tables": set(inspect(connection).get_table_names()),
                "load_columns": sorted(c["name"] for c in inspect(connection).get_columns("loads")), "guard": guard,
                "report_guard": connection.execute(text(
                    "SELECT count(*) FROM pg_proc p WHERE p.proname = 'amaze_guard_report' "
                    "AND p.pronamespace = current_schema()::regnamespace")).scalar_one()}


def test_0035_adds_reports_and_downgrade_restores_0034(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0034")
    before = _0035_state(engine)
    command.upgrade(config, "0035")
    up = _0035_state(engine)
    assert "reports" in up["tables"] and "reports" not in before["tables"]
    assert "rerun_by" in up["load_columns"] and "rerun_by" not in before["load_columns"]
    assert "rerun_by" in up["guard"] and "rerun_by" not in before["guard"] and up["report_guard"] == 1
    command.downgrade(config, "0034")
    assert _0035_state(engine) == before
    command.upgrade(config, "0035")
    assert _0035_state(engine) == up


def test_0035_downgrade_refuses_while_a_report_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0035")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO reports (kind, subject_id, subject_role, period_start, period_end, version, numbers, "
            "numbers_sha256, narrative_status, generated_by) VALUES ('daily', 'dev-data-owner', 'data_owner', "
            "'2026-11-02', '2026-11-03', 1, '{}', 'x', 'none', 'job')"))
    with pytest.raises(DBAPIError, match="migration 0035"):
        command.downgrade(config, "0034")


def _0036_state(engine):
    with engine.connect() as connection:
        functions = set(connection.execute(text(
            "SELECT proname FROM pg_proc WHERE proname LIKE 'amaze_%profile%' "
            "AND pronamespace = current_schema()::regnamespace")).scalars())
        may_delete = connection.execute(text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'amaze_may_delete' "
            "AND p.pronamespace = current_schema()::regnamespace")).scalar_one()
        return {"tables": set(inspect(connection).get_table_names()), "functions": functions, "may_delete": may_delete}


def test_0036_adds_the_erase_and_downgrade_restores_0035(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0035")
    before = _0036_state(engine)
    command.upgrade(config, "0036")
    up = _0036_state(engine)
    assert "profile_erasures" in up["tables"] and "profile_erasures" not in before["tables"]
    assert up["functions"] == {"amaze_erase_profiles", "amaze_profile_keep_reason"} and not before["functions"]
    assert "amaze_erasable" in up["may_delete"] and "amaze_erasable" not in before["may_delete"]
    command.downgrade(config, "0035")
    assert _0036_state(engine) == before
    command.upgrade(config, "0036")
    assert _0036_state(engine) == up


def test_0036_downgrade_refuses_while_an_erase_is_recorded(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0036")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO profile_erasures (feed_id, feed_code, before, \"by\", reason, erased_count, erased_ids, "
            "erased_versions, kept, kept_count) VALUES (gen_random_uuid(), 'syn_a', now(), 'dev-operator', 'Old.', 1, "
            "ARRAY[gen_random_uuid()], ARRAY[2], '[]', 0)"))
    with pytest.raises(DBAPIError, match="migration 0036"):
        command.downgrade(config, "0035")


def _0037_state(engine):
    with engine.connect() as connection:
        def definition(name: str) -> str:
            return connection.execute(text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = :n "
                "AND p.pronamespace = current_schema()::regnamespace"), {"n": name}).scalar_one()

        triggers = set(connection.execute(text(
            "SELECT tgname FROM pg_trigger WHERE tgrelid = 'feed_go_lives'::regclass AND NOT tgisinternal")).scalars())
        return {"tables": set(inspect(connection).get_table_names()), "go_live_triggers": triggers,
                "delete_function": definition("amaze_delete_feed")}


def test_0037_adds_pipeline_runs_and_the_go_live_gate_and_downgrade_restores_0036(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0036")
    before = _0037_state(engine)
    command.upgrade(config, "0037")
    up = _0037_state(engine)
    assert "pipeline_runs" in up["tables"] and "pipeline_runs" not in before["tables"]
    assert up["go_live_triggers"] - before["go_live_triggers"] == {"trg_feed_go_lives_d_pipeline"}
    assert "pipeline_runs" in up["delete_function"] and "pipeline_runs" not in before["delete_function"]
    command.downgrade(config, "0036")
    assert _0037_state(engine) == before
    command.upgrade(config, "0037")
    assert _0037_state(engine) == up


def test_0037_downgrade_refuses_while_a_run_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0037")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_a', 'A') RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO pipeline_runs (feed_id, code_sha256, commit_hash, commit_created, stages, outcome, run_by) "
            "VALUES (:f, :sha, :c, true, CAST(:stages AS jsonb), 'passed', 'dev-operator')"),
            {"f": feed, "sha": "ab" * 32, "c": "cd" * 20, "stages": json.dumps(
                [{"stage": s, "status": "passed", "log": []} for s in ("commit", "sql_parse", "rule_check", "test_load")])})
    with pytest.raises(DBAPIError, match="migration 0037"):
        command.downgrade(config, "0036")


def test_0039_adds_schedules_and_alerts_and_downgrade_restores_0038(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0038")
    before = _0037_state(engine)
    command.upgrade(config, "0039")
    up = _0037_state(engine)
    assert {"feed_schedules", "delivery_alerts"} <= up["tables"] and not {"feed_schedules", "delivery_alerts"} & before["tables"]
    assert "feed_schedules" in up["delete_function"] and "feed_schedules" not in before["delete_function"]
    command.downgrade(config, "0038")
    assert _0037_state(engine) == before
    command.upgrade(config, "0039")
    assert _0037_state(engine) == up


def _0040_state(engine):
    with engine.connect() as connection:
        return {name: connection.execute(text(
            "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c WHERE c.conname = :n "
            "AND c.connamespace = current_schema()::regnamespace"), {"n": name}).scalar_one()
                for name in ("ck_glossary_runs_reason", "ck_onboarding_events_event")}


def test_0040_widens_two_checks_and_downgrade_restores_0039(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0039")
    before = _0040_state(engine)
    command.upgrade(config, "0040")
    up = _0040_state(engine)
    assert "column_requested" in up["ck_glossary_runs_reason"] and "column_requested" not in before["ck_glossary_runs_reason"]
    assert "glossary_requested" in up["ck_onboarding_events_event"]
    assert "glossary_requested" not in before["ck_onboarding_events_event"]
    assert "chain_started" in up["ck_onboarding_events_event"]  # the 0032 names stay: old history is still readable
    command.downgrade(config, "0039")
    assert _0040_state(engine) == before
    command.upgrade(config, "0040")
    assert _0040_state(engine) == up


def test_0040_downgrade_refuses_while_a_glossary_request_event_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0040")
    with engine.begin() as connection:
        feed = connection.execute(text(
            "INSERT INTO feeds (code, name, source_code, connector, source_ref) "
            "VALUES ('syn_req_mig', 'Req', 'syn_req_mig', 'local_file', 'files/x.csv') RETURNING id")).scalar_one()
        session = connection.execute(text(
            "INSERT INTO onboarding_sessions (feed_id, current_step, step_states, created_by) VALUES "
            "(:f, 'mapping', CAST(:s AS jsonb), 'dev-operator') RETURNING id"),
            {"f": feed, "s": '{"upload": "done", "profile": "done", "glossary": "waiting", "mapping": "ready", '
                             '"transformations": "waiting", "rules": "waiting", "go_live": "waiting", '
                             '"first_load": "waiting", "product_ready": "waiting"}'}).scalar_one()
        connection.execute(text("INSERT INTO onboarding_events (session_id, step, event, actor) "
                                "VALUES (:s, 'mapping', 'glossary_requested', 'dev-operator')"), {"s": session})
    with pytest.raises(DBAPIError, match="migration 0040"):
        command.downgrade(config, "0039")


def test_0039_downgrade_refuses_while_a_schedule_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0039")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_a', 'A') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO feed_schedules (feed_id, version, kind, frequency, expected_time, decided_by) "
                                "VALUES (:f, 1, 'recurring', 'daily', '07:00', 'dev-operator')"), {"f": feed})
    with pytest.raises(DBAPIError, match="migration 0039"):
        command.downgrade(config, "0038")


def test_0041_adds_impact_records_and_one_event_name_and_downgrade_restores_0040(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0040")
    before = _0040_state(engine)
    command.upgrade(config, "0041")
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
    up = _0040_state(engine)
    assert "impact_records" in tables
    assert "overlap_choice" in up["ck_onboarding_events_event"] and "overlap_choice" not in before["ck_onboarding_events_event"]
    assert "glossary_requested" in up["ck_onboarding_events_event"]  # every earlier name stays
    assert up["ck_glossary_runs_reason"] == before["ck_glossary_runs_reason"]  # nothing else changed
    command.downgrade(config, "0040")
    with engine.connect() as connection:
        assert "impact_records" not in set(inspect(connection).get_table_names())
    assert _0040_state(engine) == before
    command.upgrade(config, "0041")
    assert _0040_state(engine) == up


def test_0041_downgrade_refuses_while_an_impact_record_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0041")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO impact_records (change_key, kind, feed_id, feed_code, product_code, severity, approved_by, summary, "
            "detail) VALUES ('feed_paused:x:1', 'feed_paused', gen_random_uuid(), 'syn_a', 'syn_a', 'changed', 'dev-operator', "
            "'paused', '{}')"))
    with pytest.raises(DBAPIError, match="migration 0041"):
        command.downgrade(config, "0040")


def test_0041_downgrade_refuses_while_an_overlap_choice_event_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0041")
    with engine.begin() as connection:
        feed = connection.execute(text(
            "INSERT INTO feeds (code, name, source_code, connector, source_ref) "
            "VALUES ('syn_ovl_mig', 'Ovl', 'syn_ovl_mig', 'local_file', 'files/x.csv') RETURNING id")).scalar_one()
        session = connection.execute(text(
            "INSERT INTO onboarding_sessions (feed_id, current_step, step_states, created_by) VALUES "
            "(:f, 'profile', CAST(:s AS jsonb), 'dev-operator') RETURNING id"),
            {"f": feed, "s": '{"upload": "done", "profile": "ready", "glossary": "waiting", "mapping": "waiting", '
                             '"transformations": "waiting", "rules": "waiting", "go_live": "waiting", '
                             '"first_load": "waiting", "product_ready": "waiting"}'}).scalar_one()
        connection.execute(text("INSERT INTO onboarding_events (session_id, step, event, actor) "
                                "VALUES (:s, 'upload', 'overlap_choice', 'dev-operator')"), {"s": session})
    with pytest.raises(DBAPIError, match="migration 0041"):
        command.downgrade(config, "0040")


DEFECT_OBJECTS = {"defects", "defect_events", "defect_dismissals"}


def _defect_function_exists(engine) -> bool:
    with engine.connect() as connection:
        return bool(connection.execute(text("SELECT to_regprocedure('amaze_guard_defect_event()') IS NOT NULL")).scalar_one())


def test_0042_adds_the_defect_tables_view_and_guard_and_downgrade_removes_them(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0041")
    with engine.connect() as connection:
        assert not DEFECT_OBJECTS & set(inspect(connection).get_table_names())
    assert not _defect_function_exists(engine)
    command.upgrade(config, "0042")
    with engine.connect() as connection:
        assert DEFECT_OBJECTS <= set(inspect(connection).get_table_names())
        assert "defect_current" in set(inspect(connection).get_view_names())
    assert _defect_function_exists(engine)
    command.downgrade(config, "0041")
    with engine.connect() as connection:
        assert not DEFECT_OBJECTS & set(inspect(connection).get_table_names())
        assert "defect_current" not in set(inspect(connection).get_view_names())
    assert not _defect_function_exists(engine)
    command.upgrade(config, "0042")  # and up again


@pytest.mark.parametrize("insert", [
    "INSERT INTO defects (title, source_kind, source_ref, severity, owner, created_by) "
    "VALUES ('t', 'manual', 'manual|1', 'low', 'o', 'c')",
    "INSERT INTO defect_dismissals (source_kind, source_ref, marker, dismissed_by) VALUES ('manual', 'manual|1', '', 'p')"])
def test_0042_downgrade_refuses_while_a_defect_or_a_dismissal_exists(scratch_schema, insert):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0042")
    with engine.begin() as connection:
        connection.execute(text(insert))
    with pytest.raises(DBAPIError, match="migration 0042"):
        command.downgrade(config, "0041")


def test_0042_downgrade_refuses_while_a_defect_event_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0042")
    with engine.begin() as connection:
        defect = connection.execute(text(
            "INSERT INTO defects (title, source_kind, source_ref, severity, owner, created_by) "
            "VALUES ('t', 'manual', 'manual|2', 'low', 'o', 'c') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO defect_events (defect_id, event, to_value, actor) VALUES (:d, 'raised', 'open', 'c')"),
                           {"d": defect})
    with pytest.raises(DBAPIError, match="migration 0042"):
        command.downgrade(config, "0041")


def _role_checks(engine) -> dict[str, str]:
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname IN "
            "('ck_proposals_known_roles', 'ck_approvals_role', 'ck_product_grants_known_role', 'ck_proposals_exception_fix') "
            "AND connamespace = current_schema()::regnamespace"))  # this schema only (xdist)
        return {name: definition for name, definition in rows}


def test_0043_adds_exception_manager_to_the_role_checks_and_downgrade_takes_it_out(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0042")
    assert not any("exception_manager" in d for d in _role_checks(engine).values())
    command.upgrade(config, "0043")
    after = _role_checks(engine)
    assert set(after) == {"ck_proposals_known_roles", "ck_approvals_role", "ck_product_grants_known_role",
                          "ck_proposals_exception_fix"}
    assert all("exception_manager" in d for d in after.values())
    assert "data_steward" in after["ck_proposals_exception_fix"]  # the old shape stays valid: no row is rewritten
    command.downgrade(config, "0042")
    assert not any("exception_manager" in d for d in _role_checks(engine).values())
    command.upgrade(config, "0043")  # and up again


REPORT = ("INSERT INTO reports (kind, subject_id, subject_role, period_start, period_end, version, numbers, numbers_sha256, "
          "narrative_status, generated_by) VALUES ('daily', 'dev-exceptions', 'exception_manager', '2026-11-02', '2026-11-03', 1, "
          "'{}', 'x', 'none', 'job')")


def _report_check(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_reports_subject_role' "
            "AND connamespace = current_schema()::regnamespace")).scalar_one()


def test_0044_lets_an_exception_manager_have_a_report_and_downgrade_takes_it_back(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0043")
    assert "exception_manager" not in _report_check(engine)
    with pytest.raises(DBAPIError, match="ck_reports_subject_role"):
        with engine.begin() as connection:
            connection.execute(text(REPORT))
    command.upgrade(config, "0044")
    assert "exception_manager" in _report_check(engine) and "data_steward" in _report_check(engine)
    with engine.begin() as connection:
        connection.execute(text(REPORT))
    with pytest.raises(RuntimeError, match="Downgrade of 0044 stops: 1 reports"):
        command.downgrade(config, "0043")
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE reports DISABLE TRIGGER trg_reports_append_only"))
        connection.execute(text("DELETE FROM reports"))
        connection.execute(text("ALTER TABLE reports ENABLE TRIGGER trg_reports_append_only"))
    command.downgrade(config, "0043")
    assert "exception_manager" not in _report_check(engine)
    command.upgrade(config, "0044")  # and up again


GET_DATA_OBJECTS = {"query_runs", "saved_queries", "saved_query_versions", "saved_query_events"}


def _proposal_kinds(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_proposals_kind' "
            "AND connamespace = current_schema()::regnamespace")).scalar_one()


def test_0045_adds_the_get_this_data_tables_and_the_query_kind_and_downgrade_removes_them(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0044")
    assert "query_spec" not in _proposal_kinds(engine)
    with engine.connect() as connection:
        assert not GET_DATA_OBJECTS & set(inspect(connection).get_table_names())
    command.upgrade(config, "0045")
    assert "query_spec" in _proposal_kinds(engine) and "glossary_import" in _proposal_kinds(engine)  # every old kind stays valid
    with engine.connect() as connection:
        assert GET_DATA_OBJECTS <= set(inspect(connection).get_table_names())
        assert "saved_query_current" in set(inspect(connection).get_view_names())
    command.downgrade(config, "0044")
    assert "query_spec" not in _proposal_kinds(engine)
    with engine.connect() as connection:
        assert not GET_DATA_OBJECTS & set(inspect(connection).get_table_names())
        assert "saved_query_current" not in set(inspect(connection).get_view_names())
        assert not connection.execute(text("SELECT to_regprocedure('amaze_guard_saved_query_version()') IS NOT NULL")).scalar_one()
    command.upgrade(config, "0045")  # and up again


@pytest.mark.parametrize("insert", [
    "INSERT INTO query_runs (user_id, product_id, product_code, load_id, kind, spec, spec_hash, rows_matched, rows_returned, ms) "
    "VALUES ('u', gen_random_uuid(), 'p', gen_random_uuid(), 'view', '{}', repeat('a', 64), 0, 0, 1)",
    "INSERT INTO saved_queries (owner_id, product_id, product_code) VALUES ('u', gen_random_uuid(), 'p')"])
def test_0045_downgrade_refuses_while_a_run_or_a_saved_query_exists(scratch_schema, insert):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0045")
    with engine.begin() as connection:
        connection.execute(text(insert))
    with pytest.raises(DBAPIError, match="migration 0045"):
        command.downgrade(config, "0044")


def test_0045_downgrade_refuses_while_a_query_proposal_exists(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0045")
    with engine.begin() as connection:
        log = connection.execute(text(
            "INSERT INTO proposal_log (agent_name, provider, model, model_version, prompt_id, prompt_version, input_ref, output, "
            "latency_ms) VALUES ('QueryBuilderAgent', 'mock', 'mock', '1', 'query_builder', 'v1', 'k', CAST('{}' AS jsonb), 0) "
            "RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles) VALUES (:l, 'query_spec', "
            "CAST('{\"product_code\": \"p\", \"asked_by\": \"u\", \"spec\": {}}' AS jsonb), 'A2', ARRAY['requester'])"), {"l": log})
    with pytest.raises(DBAPIError, match="migration 0045"):
        command.downgrade(config, "0044")


def test_0046_adds_the_column_held_event_and_downgrade_removes_it(scratch_schema):
    engine, url = scratch_schema
    config = alembic_config(url)
    query = text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_onboarding_events_event' "
                 "AND connamespace = CAST(current_schema() AS regnamespace)")
    for target, held in (("0046", True), ("0045", False), ("0046", True)):
        (command.upgrade if held else command.downgrade)(config, target)
        with engine.connect() as connection:
            assert ("column_held" in connection.execute(query).scalar_one()) is held, target


def test_0047_adds_the_sla_tables_and_downgrade_refuses_while_an_sla_exists(scratch_schema):
    """Phase 7.31: up, down (empty), up again; then a downgrade with an SLA row stops, naming 0047."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0047")
    command.downgrade(config, "0046")
    assert "sla_configs" not in inspect(engine).get_table_names()
    command.upgrade(config, "0047")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_sla_down', 'x') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO sla_configs (feed_id, version, decided_by) VALUES (:f, 1, 'p')"), {"f": feed})
    with pytest.raises(DBAPIError, match="migration 0047"):
        command.downgrade(config, "0046")


def _function_text(engine, name: str) -> str:
    with engine.connect() as connection:
        return connection.execute(text(f"SELECT pg_get_functiondef('{name}'::regproc)")).scalar_one()


def test_0048_adds_rule_errors_and_the_certification_rule_and_downgrade_refuses_while_one_exists(scratch_schema):
    """Phase 7.33b: up, down (empty: 0034's certification check and 0047's delete come back), up again; then a downgrade
    with a rule error stops, naming 0048."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0048")
    assert "rule_errors" in _function_text(engine, "amaze_guard_load_certification")
    assert "rule_errors" in _function_text(engine, "amaze_delete_feed")
    command.downgrade(config, "0047")
    assert "rule_errors" not in inspect(engine).get_table_names()
    assert "rule_errors" not in _function_text(engine, "amaze_guard_load_certification")
    assert "rule_errors" not in _function_text(engine, "amaze_delete_feed")
    command.upgrade(config, "0048")
    with engine.begin() as connection:
        _log, feed = _a_log_and_a_feed(connection)
        load = connection.execute(text("INSERT INTO loads (feed_id, file_ref, purpose) VALUES (:f, 'raw/a.csv', "
                                       "'go_live_test') RETURNING id"), {"f": feed}).scalar_one()
        connection.execute(text("ALTER TABLE rule_errors DISABLE TRIGGER trg_rule_errors_a_guard"))  # no scheduled load here
        connection.execute(text("INSERT INTO rule_errors (feed_id, load_id, rule_key, error, at) "
                                "VALUES (:f, :l, 'r', 'boom', now())"), {"f": feed, "l": load})
        connection.execute(text("ALTER TABLE rule_errors ENABLE TRIGGER trg_rule_errors_a_guard"))
    with pytest.raises(DBAPIError, match="migration 0048"):
        command.downgrade(config, "0047")


def test_0049_adds_feed_dependencies_and_downgrade_refuses_while_a_row_exists(scratch_schema):
    """Phase 7.32a: up, down (empty: 0048's delete function comes back), up again; then a downgrade with a dependency version
    stops, naming 0049."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0049")
    names = inspect(engine).get_table_names()
    assert {"feed_dependencies", "dependency_waits", "dependency_wait_closures"} <= set(names)
    assert "feed_dependencies" in _function_text(engine, "amaze_delete_feed")
    command.downgrade(config, "0048")
    assert "feed_dependencies" not in inspect(engine).get_table_names()
    assert "feed_dependencies" not in _function_text(engine, "amaze_delete_feed")
    command.upgrade(config, "0049")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_dep_down', 'x') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO feed_dependencies (feed_id, version, depends_on, decided_by) "
                                "VALUES (:f, 1, '{}', 'p')"), {"f": feed})
    with pytest.raises(DBAPIError, match="migration 0049"):
        command.downgrade(config, "0048")


def test_0050_adds_rule_references_and_downgrade_refuses_while_a_rule_declares_one(scratch_schema):
    """Phase 7.32b: up (the column and the trigger's comparison), down (0018's function back), up again; then a downgrade with a
    rules row that declares a reference stops, naming 0050."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0050")
    assert "rule_references" in {c["name"] for c in inspect(engine).get_columns("rules")}
    assert "rule_references" in _function_text(engine, "amaze_require_rule_matches_proposal")
    command.downgrade(config, "0049")
    assert "rule_references" not in {c["name"] for c in inspect(engine).get_columns("rules")}
    assert "rule_references" not in _function_text(engine, "amaze_require_rule_matches_proposal")
    command.upgrade(config, "0050")
    refs = '[{"feed_code": "syn_b", "element_key": "isin"}]'
    with engine.begin() as connection:
        log, feed = _a_log_and_a_feed(connection)
        proposal = connection.execute(text(
            "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id) VALUES "
            "(:l, 'rule', CAST(:p AS jsonb), 'A2', '{data_steward}', :f) RETURNING id"),
            {"l": log, "f": feed, "p": '{"rule_key": "r", "sql": "SELECT _row FROM curated", "description": "d", '
                                         f'"references": {refs}}}'}).scalar_one()
        connection.execute(text("ALTER TABLE rules DISABLE TRIGGER USER"))  # no approval or registered feed here
        connection.execute(text("INSERT INTO rules (feed_id, rule_key, version, sql, description, proposal_id, rule_references) "
                                "VALUES (:f, 'r', 1, 'SELECT _row FROM curated', 'd', :p, CAST(:r AS jsonb))"),
                           {"f": feed, "p": proposal, "r": refs})
        connection.execute(text("ALTER TABLE rules ENABLE TRIGGER USER"))
    with pytest.raises(DBAPIError, match="migration 0050"):
        command.downgrade(config, "0049")


API_KEY_OBJECTS = {"api_keys", "api_key_events"}


def _query_run_kinds(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_query_runs_kind' "
            "AND connamespace = current_schema()::regnamespace")).scalar_one()


@pytest.mark.parametrize("blocker", ["key", "json_run"])
def test_0051_adds_api_keys_and_the_new_run_kinds_and_downgrade_refuses_while_either_is_used(scratch_schema, blocker):
    """Phase 7.34: up (the two tables, the view, the run kinds and api_key_id), down (0050's shape), up again; then a downgrade
    with an api key, or with a json run, stops naming 0051."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0051")
    assert API_KEY_OBJECTS <= set(inspect(engine).get_table_names()) and "api_key_current" in inspect(engine).get_view_names()
    assert "'json'" in _query_run_kinds(engine) and "api_key_id" in {c["name"] for c in inspect(engine).get_columns("query_runs")}
    command.downgrade(config, "0050")
    assert not API_KEY_OBJECTS & set(inspect(engine).get_table_names())
    assert "'json'" not in _query_run_kinds(engine)
    assert "api_key_id" not in {c["name"] for c in inspect(engine).get_columns("query_runs")}
    command.upgrade(config, "0051")
    with engine.begin() as connection:
        q = connection.execute(text("INSERT INTO saved_queries (owner_id, product_id, product_code) "
                                    "VALUES ('u', gen_random_uuid(), 'syn_x') RETURNING id")).scalar_one()
        if blocker == "key":
            connection.execute(text("INSERT INTO api_keys (owner_id, saved_query_id, label, key_hash) VALUES ('u', :q, 'k', :h)"),
                               {"q": q, "h": "a" * 64})
        else:
            connection.execute(text(
                "INSERT INTO query_runs (user_id, product_id, product_code, load_id, kind, spec, spec_hash, rows_matched, "
                "rows_returned, ms) VALUES ('u', gen_random_uuid(), 'syn_x', gen_random_uuid(), 'json', '{}', :h, 0, 0, 0)"),
                {"h": "a" * 64})
    with pytest.raises(DBAPIError, match="migration 0051"):
        command.downgrade(config, "0050")


def test_0054_adds_the_rejected_onboarding_and_downgrade_refuses_while_one_exists(scratch_schema):
    """Phase 7.36d: only the status CHECK changes; up, down (empty), up again; then a downgrade with a rejected onboarding
    stops, naming 0054."""
    engine, url = scratch_schema
    config = alembic_config(url)

    def check() -> str:
        with engine.connect() as connection:
            return _check_definition(connection, "onboarding_sessions", "ck_onboarding_sessions_status")

    command.upgrade(config, "0053")
    before = check()
    command.upgrade(config, "0054")
    assert "'rejected'" in check() and "'rejected'" not in before
    command.downgrade(config, "0053")
    assert check() == before
    command.upgrade(config, "0054")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_rej_down', 'x') RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO onboarding_sessions (feed_id, current_step, step_states, status, created_by) VALUES "
            "(:f, 'profile', CAST(:s AS jsonb), 'rejected', 'dev-operator')"),
            {"f": feed, "s": '{"upload": "done", "profile": "done", "glossary": "waiting", "mapping": "waiting", '
                             '"transformations": "waiting", "rules": "waiting", "go_live": "waiting", '
                             '"first_load": "waiting", "product_ready": "waiting"}'})
    with pytest.raises(DBAPIError, match="migration 0054"):
        command.downgrade(config, "0053")


def test_0055_adds_the_security_master_and_downgrade_refuses_while_a_row_exists(scratch_schema):
    """Phase 7.37a: up, down (empty: 0053's delete function comes back, the sequence goes), up again; then a downgrade with a
    master-source version stops, naming 0055."""
    engine, url = scratch_schema
    config = alembic_config(url)
    tables = {"feed_master_sources", "securities", "security_xref", "security_master", "security_equity", "security_issuer",
              "security_events", "mastering_runs"}
    command.upgrade(config, "0055")
    assert tables <= set(inspect(engine).get_table_names())
    assert all(t in _function_text(engine, "amaze_delete_feed") for t in tables)
    command.downgrade(config, "0054")
    assert not tables & set(inspect(engine).get_table_names())
    assert "securities" not in _function_text(engine, "amaze_delete_feed")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT to_regclass('security_internal_id_seq')")).scalar_one() is None
    command.upgrade(config, "0055")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_master_down', 'x') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO feed_master_sources (feed_id, version, kind, provider, decided_by) "
                                "VALUES (:f, 1, 'security_master', 'bloomberg', 'p')"), {"f": feed})
    with pytest.raises(DBAPIError, match="migration 0055"):
        command.downgrade(config, "0054")


def test_0056_adds_match_conflicts_and_downgrade_refuses_while_a_mark_exists(scratch_schema, monkeypatch):
    """Phase 7.37b: up, down (empty: 0055's delete function comes back, the column goes), up again; then a downgrade with an
    invalid mark in the cross-reference stops, naming 0056."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0056")
    assert {"match_conflicts", "match_conflict_decisions"} <= set(inspect(engine).get_table_names())
    assert "invalid_reason" in {c["name"] for c in inspect(engine).get_columns("security_xref")}
    assert "match_conflicts" in _function_text(engine, "amaze_delete_feed")
    command.downgrade(config, "0055")
    assert "match_conflicts" not in inspect(engine).get_table_names()
    assert "invalid_reason" not in {c["name"] for c in inspect(engine).get_columns("security_xref")}
    assert "match_conflicts" not in _function_text(engine, "amaze_delete_feed")
    assert "securities" in _function_text(engine, "amaze_delete_feed")  # 0055's version
    command.upgrade(config, "0056")
    from sqlalchemy.orm import Session

    from core.steps.master_source import set_master_source
    from tests.conftest import dev_user_for
    from tests.configured import a_registered_feed, certified_load

    with Session(engine) as session:  # made the way the guards allow: a released load, then its security and the mark
        feed = a_registered_feed(session, "syn_mark_down")
        set_master_source(session, feed_id=feed, kind="security_master", provider="bloomberg",
                          user=dev_user_for("backend_team"))
        from core.repositories.run_events import RunEventRepository

        # 7.40: the arrival writes no run event, as at 0056 (run_events comes with 0060)
        monkeypatch.setattr(RunEventRepository, "add", lambda self, **kw: None)
        from core.repositories.dependencies import DependencyRepository

        # 7.41: the feed has no dependency; the read of feed_dependencies.depends_on_jobs (0061) is left out at 0056
        monkeypatch.setattr(DependencyRepository, "current", lambda self, feed_id: None)
        load = certified_load(session, feed, "released", values=[{"figi": "BBGXYZ123456"}])
        monkeypatch.undo()
        # 7.37c: written with SQL, as 0056 holds it (today's master_load() also reads 0057's tables, absent at 0056)
        params = {"l": load.id, "f": feed}
        session.execute(text("INSERT INTO securities (internal_id, provider, provider_id, first_load_id, feed_id) "
                             "VALUES ('AMZ900001', 'bloomberg', 'BBGXYZ123456', :l, :f)"), params)
        session.execute(text("INSERT INTO security_xref (internal_id, id_type, value, provider, invalid_reason, load_id, "
                             "feed_id) VALUES ('AMZ900001', 'ID_ISIN', 'US0000000009', 'bloomberg', 'wrong check digit', "
                             ":l, :f)"), params)
        session.commit()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM security_xref WHERE invalid_reason IS NOT NULL")).scalar_one() == 1
    with pytest.raises(DBAPIError, match="migration 0056"):
        command.downgrade(config, "0055")


def test_0057_adds_the_gold_copy_and_downgrade_refuses_while_a_refinitiv_source_exists(scratch_schema):
    """Phase 7.37c: up (version 1 of the hierarchy written, refinitiv accepted), down (empty: 0056's delete function and the
    Bloomberg-only checks come back), up again; then a downgrade with a Refinitiv source stops, naming 0057."""
    engine, url = scratch_schema
    config = alembic_config(url)
    tables = {"security_source_values", "gold_hierarchies", "security_gold"}
    command.upgrade(config, "0057")
    assert tables <= set(inspect(engine).get_table_names())
    assert "security_gold" in _function_text(engine, "amaze_delete_feed")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version, default_order, overrides, decided_by FROM gold_hierarchies")).one() == (
            1, ["bloomberg", "refinitiv"], {"eqy_sh_out": ["refinitiv", "bloomberg"],
                                            "eqy_free_float_pct": ["refinitiv", "bloomberg"]}, "seed")
    command.downgrade(config, "0056")
    assert not tables & set(inspect(engine).get_table_names())
    assert "security_gold" not in _function_text(engine, "amaze_delete_feed")
    assert "match_conflicts" in _function_text(engine, "amaze_delete_feed")  # 0056's version
    command.upgrade(config, "0057")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_rft_down', 'x') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO feed_master_sources (feed_id, version, kind, provider, decided_by) "
                                "VALUES (:f, 1, 'security_master', 'refinitiv', 'p')"), {"f": feed})
    with pytest.raises(DBAPIError, match="migration 0057"):
        command.downgrade(config, "0056")


def test_0058_adds_the_rule_spec_kind_and_rule_previews_and_downgrade_refuses_while_a_rule_spec_exists(scratch_schema):
    """Phase 7.38: up (the kind, the shape check, rule_previews, the new delete function), down (empty: 0057's delete function
    and kinds come back), up again; then a downgrade with a rule_spec proposal stops, naming 0058."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0058")
    assert "rule_previews" in inspect(engine).get_table_names()
    assert "rule_spec" in _proposal_kinds(engine) and "query_spec" in _proposal_kinds(engine)  # every old kind stays valid
    assert "rule_previews" in _function_text(engine, "amaze_delete_feed")
    assert "security_gold" in _function_text(engine, "amaze_delete_feed")  # 0057's steps are kept
    command.downgrade(config, "0057")
    assert "rule_previews" not in inspect(engine).get_table_names()
    assert "rule_spec" not in _proposal_kinds(engine)
    assert "rule_previews" not in _function_text(engine, "amaze_delete_feed")
    command.upgrade(config, "0058")
    with engine.begin() as connection:
        log = connection.execute(text(
            "INSERT INTO proposal_log (agent_name, provider, model, model_version, prompt_id, prompt_version, input_ref, output, "
            "latency_ms) VALUES ('RuleBuilderAgent', 'mock', 'mock', '1', 'rule_builder', 'v1', 'k', CAST('{}' AS jsonb), 0) "
            "RETURNING id")).scalar_one()
        connection.execute(text(
            "INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles) VALUES (:l, 'rule_spec', "
            "CAST('{\"feed_id\": \"f\", \"feed_code\": \"c\", \"asked_by\": \"u\", \"spec\": {}}' AS jsonb), 'A2', "
            "ARRAY['data_steward'])"), {"l": log})
    with pytest.raises(DBAPIError, match="migration 0058"):
        command.downgrade(config, "0057")


def test_0059_adds_teams_and_sla_events_and_downgrade_refuses_while_a_team_exists(scratch_schema):
    """Phase 7.39: up (the five tables, the catalogue, the conversion, the new delete function), down (empty), up again."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0059")
    tables = set(inspect(engine).get_table_names())
    assert {"teams", "sla_event_types", "sla_config_events", "sla_ladder_steps", "escalation_team_sends"} <= tables
    assert "escalation_team_sends" in _function_text(engine, "amaze_delete_feed")
    assert "rule_previews" in _function_text(engine, "amaze_delete_feed")  # 0058's steps are kept
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM sla_event_types")).scalar_one() == 8
    command.downgrade(config, "0058")
    tables = set(inspect(engine).get_table_names())
    assert not {"teams", "sla_event_types", "sla_config_events", "sla_ladder_steps", "escalation_team_sends"} & tables
    assert "escalation_team_sends" not in _function_text(engine, "amaze_delete_feed")
    command.upgrade(config, "0059")


def test_0059_converts_a_7_31_sla_and_then_downgrade_refuses_naming_0059(scratch_schema):
    """An SLA saved before 0059 (late with two levels, running long) becomes events on one-member teams; the downgrade stops."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0058")
    with engine.begin() as connection:
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_sla_conv', 'x') RETURNING id")).scalar_one()
        sla = connection.execute(text("INSERT INTO sla_configs (feed_id, version, decided_by, running_long_minutes) "
                                      "VALUES (:f, 1, 'p', 45) RETURNING id"), {"f": feed}).scalar_one()
        for event, level, minutes, who in (("late", 1, 0, "dev-exceptions"), ("late", 2, 30, "dev-operator"),
                                           ("running_long", 1, 0, "dev-operator")):
            connection.execute(text(
                "INSERT INTO sla_levels (feed_id, sla_config_id, event, level, minutes, recipients, side) "
                "VALUES (:f, :c, :e, :l, :m, ARRAY[:w], 'receiver')"), {"f": feed, "c": sla, "e": event, "l": level, "m": minutes,
                                                                        "w": who})
    command.upgrade(config, "0059")
    with engine.connect() as connection:
        events = connection.execute(text("SELECT event, sla_minutes FROM sla_config_events WHERE sla_config_id = :c "
                                         "ORDER BY event"), {"c": sla}).all()
        assert [tuple(e) for e in events] == [("running_long", 45), ("upstream_delayed", None), ("waiting_for_file", None)]
        steps = connection.execute(text(
            "SELECT s.event, s.level, s.after_minutes, t.name, s.channels, s.impact FROM sla_ladder_steps s "
            "JOIN teams t ON t.team_id = s.team_id WHERE s.sla_config_id = :c AND s.event = 'waiting_for_file' "
            "ORDER BY s.level"), {"c": sla}).all()
        assert [tuple(r) for r in steps] == [
            ("waiting_for_file", 1, 0, "dev-exceptions", ["in_app"], None),
            ("waiting_for_file", 2, 30, "dev-operator", ["in_app"], "Converted from the 7.31 ladder: impact not stated yet.")]
        assert connection.execute(text("SELECT count(*) FROM teams")).scalar_one() == 2  # dev-operator's team is reused
    with pytest.raises(DBAPIError, match="migration 0059"):
        command.downgrade(config, "0058")


def test_0060_adds_run_events_and_next_step_and_downgrade_refuses_while_a_run_event_exists(scratch_schema):
    """Phase 7.40: up (run_events, its guard, the seeded next steps, the new delete function), down (empty), up again; then a
    downgrade with a run event stops, naming 0060."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0060")
    assert "run_events" in inspect(engine).get_table_names()
    assert "run_events" in _function_text(engine, "amaze_delete_feed")
    assert "escalation_team_sends" in _function_text(engine, "amaze_delete_feed")  # 0059's steps are kept
    with engine.connect() as connection:
        steps = dict(connection.execute(text("SELECT code, next_step FROM sla_event_types")).all())
    assert len(steps) == 8 and all(steps.values())
    assert steps["waiting_for_file"] == "Call the provider's support team and ask when the file will be sent"
    assert steps["wrong_format"] == "Ask the provider to resend in the agreed layout"
    assert steps["exceptions_over_tolerance"] == ("Open the Exception manager; ask the provider for a fresh file if the "
                                                  "errors are theirs")
    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as connection:
        connection.execute(text("UPDATE sla_event_types SET next_step = 'x' WHERE code = 'success'"))  # the trigger is on again
    command.downgrade(config, "0059")
    assert "run_events" not in inspect(engine).get_table_names()
    assert "run_events" not in _function_text(engine, "amaze_delete_feed")
    assert "next_step" not in {c["name"] for c in inspect(engine).get_columns("sla_event_types")}
    command.upgrade(config, "0060")
    with engine.begin() as connection:
        _log, feed = _a_log_and_a_feed(connection)
        load = connection.execute(text("INSERT INTO loads (feed_id, file_ref, purpose) VALUES (:f, 'raw/a.csv', "
                                       "'go_live_test') RETURNING id"), {"f": feed}).scalar_one()
        other = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_0060_other', 'x') RETURNING id")).scalar_one()
        with pytest.raises(DBAPIError, match="not a load of feed"), connection.begin_nested():
            connection.execute(text("INSERT INTO run_events (feed_id, load_id, event, at, detail) "
                                    "VALUES (:f, :l, 'arrival_checked', now(), '{}')"), {"f": other, "l": load})
        connection.execute(text("INSERT INTO run_events (feed_id, load_id, event, at, detail) "
                                "VALUES (:f, :l, 'arrival_checked', now(), '{\"outcome\": \"on_time_complete\"}')"),
                           {"f": feed, "l": load})
    with pytest.raises(DBAPIError, match="migration 0060"):
        command.downgrade(config, "0059")


def _0061_team(connection) -> uuid.UUID:
    team = uuid.uuid4()
    connection.execute(text("INSERT INTO teams (team_id, version, name, side, users, decided_by) "
                            "VALUES (:t, 1, 'Upstream ops', 'receiver', ARRAY['dev-operator'], 'p')"), {"t": team})
    return team


def _0061_job(connection, team: uuid.UUID, *, code: str = "UPSTREAM_EOD", job: uuid.UUID | None = None,
              version: int = 1) -> uuid.UUID:
    job = job or uuid.uuid4()
    connection.execute(text("INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                            "VALUES (:j, :c, :v, 'Upstream end of day', :t, 'p')"),
                       {"j": job, "c": code, "v": version, "t": team})
    return job


def test_0061_adds_external_jobs_and_downgrade_refuses_while_a_job_exists(scratch_schema):
    """Phase 7.41: up (the two tables, the two columns, the new guard and CHECK), down (empty: 0049's guard and CHECK come
    back), up again; then a downgrade with an external job stops, naming 0061."""
    engine, url = scratch_schema
    config = alembic_config(url)
    command.upgrade(config, "0061")
    tables = set(inspect(engine).get_table_names())
    assert {"external_jobs", "external_job_runs"} <= tables
    assert "depends_on_jobs" in {c["name"] for c in inspect(engine).get_columns("feed_dependencies")}
    assert "waiting_on_jobs" in {c["name"] for c in inspect(engine).get_columns("dependency_waits")}
    assert "external_jobs" in _function_text(engine, "amaze_guard_feed_dependencies")
    assert "ix_external_job_runs_job_id_business_date" in {i["name"] for i in inspect(engine).get_indexes("external_job_runs")}
    delete_before = _function_text(engine, "amaze_delete_feed")
    command.downgrade(config, "0060")
    tables = set(inspect(engine).get_table_names())
    assert not {"external_jobs", "external_job_runs"} & tables
    assert "depends_on_jobs" not in {c["name"] for c in inspect(engine).get_columns("feed_dependencies")}
    assert "waiting_on_jobs" not in {c["name"] for c in inspect(engine).get_columns("dependency_waits")}
    assert "external_jobs" not in _function_text(engine, "amaze_guard_feed_dependencies")
    assert "cycle" in _function_text(engine, "amaze_guard_feed_dependencies")  # 0049's function is back
    assert _function_text(engine, "amaze_delete_feed") == delete_before  # 0061 does not change it
    command.upgrade(config, "0061")
    with engine.begin() as connection:
        _0061_job(connection, _0061_team(connection))
    with pytest.raises(DBAPIError, match="migration 0061"):
        command.downgrade(config, "0060")


_0061_REFUSALS = {
    "job version not next": ("version", "not the next version"),
    "job code changed": ("code", "keeps its code"),
    "job code taken": ("taken", "already the code of"),
    "job owner team unknown": ("team", "owner team"),
    "job code lower case": ("lower", "ck_external_jobs_code"),
    "job code with a space": ("space", "ck_external_jobs_code"),
    "job updated": ("update", "append-only"),
    "run of an unknown job": ("run_job", "not an external job"),
    "run after finished": ("after_finished", "finished"),
    "run outcome unknown": ("outcome", "ck_external_job_runs_outcome"),
    "run updated": ("run_update", "append-only"),
    "dependency on an unknown job": ("dep_job", "not an external job"),
    "dependency names a job twice": ("dep_twice", "named twice"),
    "wait on nothing": ("wait_empty", "ck_dependency_waits_waiting_on"),
}


@pytest.mark.parametrize("case", list(_0061_REFUSALS))
def test_0061_every_guard_refuses_its_bad_case(scratch_schema, case):
    engine, url = scratch_schema
    command.upgrade(alembic_config(url), "0061")
    what, words = _0061_REFUSALS[case]
    with engine.begin() as connection:
        team = _0061_team(connection)
        job = _0061_job(connection, team)
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_0061', 'x') RETURNING id")).scalar_one()
        connection.execute(text("INSERT INTO external_job_runs (job_id, business_date, outcome, reported_at) "
                                "VALUES (:j, '2026-12-14', 'finished', now())"), {"j": job})
    sql = {
        "version": "INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                   "VALUES (:j, 'UPSTREAM_EOD', 3, 'x', :t, 'p')",
        "code": "INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                "VALUES (:j, 'OTHER_CODE', 2, 'x', :t, 'p')",
        "taken": "INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                 "VALUES (gen_random_uuid(), 'UPSTREAM_EOD', 1, 'x', :t, 'p')",
        "team": "INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                "VALUES (gen_random_uuid(), 'NEW_JOB', 1, 'x', gen_random_uuid(), 'p')",
        "lower": "INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                 "VALUES (gen_random_uuid(), 'upstream', 1, 'x', :t, 'p')",
        "space": "INSERT INTO external_jobs (job_id, code, version, name, owner_team_id, decided_by) "
                 "VALUES (gen_random_uuid(), 'UP STREAM', 1, 'x', :t, 'p')",
        "update": "UPDATE external_jobs SET name = 'y' WHERE job_id = :j",
        "run_job": "INSERT INTO external_job_runs (job_id, business_date, outcome, reported_at) "
                   "VALUES (gen_random_uuid(), '2026-12-14', 'finished', now())",
        "after_finished": "INSERT INTO external_job_runs (job_id, business_date, outcome, reported_at) "
                          "VALUES (:j, '2026-12-14', 'failed', now())",
        "outcome": "INSERT INTO external_job_runs (job_id, business_date, outcome, reported_at) "
                   "VALUES (:j, '2026-12-15', 'started', now())",
        "run_update": "UPDATE external_job_runs SET detail = 'x' WHERE job_id = :j",
        "dep_job": "INSERT INTO feed_dependencies (feed_id, version, depends_on, depends_on_jobs, decided_by) "
                   "VALUES (:f, 1, '{}', ARRAY[gen_random_uuid()], 'p')",
        "dep_twice": "INSERT INTO feed_dependencies (feed_id, version, depends_on, depends_on_jobs, decided_by) "
                     "VALUES (:f, 1, '{}', ARRAY[CAST(:j AS uuid), CAST(:j AS uuid)], 'p')",
        "wait_empty": "INSERT INTO dependency_waits (feed_id, business_date, waiting_on, waiting_on_jobs, at) "
                      "VALUES (:f, '2026-12-14', '{}', '{}', now())",
    }[what]
    with pytest.raises(DBAPIError, match=words), engine.begin() as connection:
        connection.execute(text(sql), {"j": job, "t": team, "f": feed})


def test_0061_the_good_cases_pass(scratch_schema):
    """The same guards let the right rows in: version 2 with the same code, failed then finished, a dependency and a wait
    on a job only."""
    engine, url = scratch_schema
    command.upgrade(alembic_config(url), "0061")
    with engine.begin() as connection:
        team = _0061_team(connection)
        job = _0061_job(connection, team)
        _0061_job(connection, team, job=job, version=2)
        feed = connection.execute(text("INSERT INTO feeds (code, name) VALUES ('syn_0061', 'x') RETURNING id")).scalar_one()
        for outcome in ("failed", "failed", "finished"):
            connection.execute(text("INSERT INTO external_job_runs (job_id, business_date, outcome, reported_at) "
                                    "VALUES (:j, '2026-12-14', :o, now())"), {"j": job, "o": outcome})
        connection.execute(text("INSERT INTO external_job_runs (job_id, business_date, outcome, reported_at) "
                                "VALUES (:j, '2026-12-15', 'finished', now())"), {"j": job})
        connection.execute(text("INSERT INTO feed_dependencies (feed_id, version, depends_on, depends_on_jobs, decided_by) "
                                "VALUES (:f, 1, '{}', ARRAY[CAST(:j AS uuid)], 'p')"), {"f": feed, "j": job})
        connection.execute(text("INSERT INTO dependency_waits (feed_id, business_date, waiting_on, waiting_on_jobs, at) "
                                "VALUES (:f, '2026-12-14', '{}', ARRAY[CAST(:j AS uuid)], now())"), {"f": feed, "j": job})
        assert connection.execute(text("SELECT count(*) FROM external_job_runs")).scalar_one() == 4
