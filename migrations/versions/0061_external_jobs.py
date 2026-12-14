"""external_jobs, external_job_runs: a feed may wait for a job that Amaze does not run

Revision ID: 0061
Revises: 0060

Phase 7.41 (plan: docs/plans/phase-7.41.md, sections 2 and 3). No model call. A job is master data (a person's setting, like a
team): a change is a new version, never an edit in place (rule 7). A report is the job's own record of a run, not a proposal.

New (append-only: UPDATE, DELETE, TRUNCATE refused; neither table has a feed_id, so amaze_delete_feed() never deletes a row):
- external_jobs: one version of a job (job_id stable). trg_external_jobs_a_guard (amaze_guard_external_job()) takes the
  advisory lock 'amaze_external_jobs', then needs: version = the job's previous + 1; a later version keeps version 1's code;
  a new job's code is no other job's code; the owner team is a team.
- external_job_runs: one report of a job's run for a business date, finished or failed.
  trg_external_job_runs_a_guard (amaze_guard_external_job_run()) takes a per-job advisory lock, then needs: the job exists;
  nothing after a finished report for the same job and date (a failed job may be rerun and then finish; finished is final).

Changed:
1. feed_dependencies.depends_on_jobs (uuid[], default '{}'); amaze_guard_feed_dependencies() (as 0049 left it), new
   version: also every job exists and no job is named twice.
2. dependency_waits.waiting_on_jobs (uuid[], default '{}'); ck_dependency_waits_waiting_on counts both arrays.

amaze_delete_feed() is not changed. Downgrade stops, naming 0061, while any external_jobs row exists (a dependency or a wait
can name a job only while one exists, and a job cannot be deleted). PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
NEW_TABLES = ("external_jobs", "external_job_runs")

CODE_SQL = "code ~ '^[A-Z0-9][A-Z0-9_.-]{0,63}$'"


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _swap(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"0061 expected exactly one: {old[:70]!r}"
    return text.replace(old, new)


def _dependencies_guard_0049() -> str:
    """0049's amaze_guard_feed_dependencies(), as CREATE OR REPLACE."""
    guards = _module("0049").GUARDS
    start = guards.index("CREATE FUNCTION amaze_guard_feed_dependencies()")
    end = guards.index("CREATE FUNCTION amaze_guard_dependency_wait()")
    return _swap(guards[start:end], "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")


JOB_CHECKS = """    IF array_position(NEW.depends_on_jobs, NULL) IS NOT NULL THEN
        RAISE EXCEPTION 'feed dependencies: an external job is blank' USING ERRCODE = 'check_violation';
    END IF;
    IF cardinality(NEW.depends_on_jobs) <> (SELECT count(DISTINCT j) FROM unnest(NEW.depends_on_jobs) j) THEN
        RAISE EXCEPTION 'feed dependencies: an external job is named twice' USING ERRCODE = 'check_violation';
    END IF;
    SELECT j INTO bad FROM unnest(NEW.depends_on_jobs) j
     WHERE NOT EXISTS (SELECT 1 FROM external_jobs e WHERE e.job_id = j) LIMIT 1;
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'feed dependencies: % is not an external job', bad USING ERRCODE = 'check_violation';
    END IF;
"""


def _dependencies_guard_0061() -> str:
    """0049's guard with the job checks, before the cycle check (a job depends on nothing, so it is never in a cycle)."""
    return _swap(_dependencies_guard_0049(), "    IF EXISTS (\n        WITH RECURSIVE cur AS (",
                 JOB_CHECKS + "    IF EXISTS (\n        WITH RECURSIVE cur AS (")


GUARDS = """
CREATE FUNCTION amaze_guard_external_job() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
    first_code text;
    other uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('amaze_external_jobs'));
    SELECT COALESCE(max(version), 0) INTO last_version FROM external_jobs WHERE job_id = NEW.job_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'external job: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    IF last_version > 0 THEN
        SELECT code INTO first_code FROM external_jobs WHERE job_id = NEW.job_id AND version = 1;
        IF NEW.code IS DISTINCT FROM first_code THEN
            RAISE EXCEPTION 'external job: a job keeps its code (%)', first_code USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT job_id INTO other FROM external_jobs WHERE code = NEW.code LIMIT 1;
        IF other IS NOT NULL THEN
            RAISE EXCEPTION 'external job: % is already the code of job %', NEW.code, other USING ERRCODE = 'unique_violation';
        END IF;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM teams WHERE team_id = NEW.owner_team_id) THEN
        RAISE EXCEPTION 'external job: the owner team % is not a team', NEW.owner_team_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_external_job_run() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('amaze_external_job_runs'), hashtext(NEW.job_id::text));
    IF NOT EXISTS (SELECT 1 FROM external_jobs WHERE job_id = NEW.job_id) THEN
        RAISE EXCEPTION 'external job run: % is not an external job', NEW.job_id USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM external_job_runs WHERE job_id = NEW.job_id AND business_date = NEW.business_date
                                                 AND outcome = 'finished') THEN
        RAISE EXCEPTION 'external job run: job % already reported finished for %', NEW.job_id, NEW.business_date
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

GUARDED = (("external_jobs", "amaze_guard_external_job"), ("external_job_runs", "amaze_guard_external_job_run"))


def _id_and_created() -> list[sa.Column]:
    return [sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False)]


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _uuids(name: str) -> sa.Column:
    return sa.Column(name, postgresql.ARRAY(sa.Uuid()), server_default=sa.text("'{}'::uuid[]"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "external_jobs", *_id_and_created(),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("owner_team_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_jobs")),
        sa.UniqueConstraint("job_id", "version", name=op.f("uq_external_jobs_job_id_version")),
        _ck("external_jobs", "version", "version >= 1"),
        _ck("external_jobs", "code", CODE_SQL),
        _ck("external_jobs", "name", "length(btrim(name)) BETWEEN 1 AND 200"),
        _ck("external_jobs", "description", "description IS NULL OR length(btrim(description)) BETWEEN 1 AND 1000"),
        _ck("external_jobs", "decided_by", "length(btrim(decided_by)) > 0"),
    )
    op.create_index("ix_external_jobs_code", "external_jobs", ["code"])
    op.create_table(
        "external_job_runs", *_id_and_created(),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_job_runs")),
        _ck("external_job_runs", "outcome", "outcome IN ('finished', 'failed')"),
        _ck("external_job_runs", "detail", "detail IS NULL OR length(btrim(detail)) BETWEEN 1 AND 2000"),
    )
    op.create_index("ix_external_job_runs_job_id_business_date", "external_job_runs", ["job_id", "business_date"])
    op.execute(GUARDS)
    for table, function in GUARDED:
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
    for table in NEW_TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
        op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")

    op.add_column("feed_dependencies", _uuids("depends_on_jobs"))  # change 1
    op.execute(_dependencies_guard_0061())

    op.add_column("dependency_waits", _uuids("waiting_on_jobs"))  # change 2
    op.drop_constraint(op.f("ck_dependency_waits_waiting_on"), "dependency_waits", type_="check")
    op.create_check_constraint(op.f("ck_dependency_waits_waiting_on"), "dependency_waits",
                               "cardinality(waiting_on) + cardinality(waiting_on_jobs) >= 1")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM external_jobs) THEN
                RAISE EXCEPTION 'migration 0061 cannot be downgraded: there are external jobs, which 0060 cannot hold';
            END IF;
        END $$;
        """)
    op.drop_constraint(op.f("ck_dependency_waits_waiting_on"), "dependency_waits", type_="check")
    op.create_check_constraint(op.f("ck_dependency_waits_waiting_on"), "dependency_waits", "cardinality(waiting_on) >= 1")
    op.drop_column("dependency_waits", "waiting_on_jobs")
    op.execute(_dependencies_guard_0049())
    op.drop_column("feed_dependencies", "depends_on_jobs")
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
    for _table, function in GUARDED:
        op.execute(f"DROP FUNCTION {function}()")
