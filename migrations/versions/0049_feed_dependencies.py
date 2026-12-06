"""feed_dependencies, dependency_waits, dependency_wait_closures: a feed waits for the feeds it depends on

Revision ID: 0049
Revises: 0048

Phase 7.32a (plan: docs/plans/phase-7.32a.md). No model call. A feed's dependencies are a person's setting, not an agent's
proposal; rule 7 holds: a change is a new version with the whole list, never an edit in place.

- feed_dependencies: one version of a feed's dependencies (depends_on uuid[], may be empty). trg_feed_dependencies_a_guard
  takes the transaction advisory lock 'amaze_feed_dependencies' (two changes that would close a cycle between them go one
  after the other), then needs: version = the feed's previous version + 1; no feed twice; not the feed itself; every named
  feed registered (stage registered or paused); no cycle through the current version of every feed, at any depth.
- dependency_waits: a fetch-and-load that did not start because a dependency had not released data for the business date.
  trg_dependency_waits_a_guard: waiting_on is not the feed itself, and the feed has no other open wait (open: no closure).
- dependency_wait_closures: one per wait, dependencies_ready or business_date_over (trg_dependency_wait_closures_a_guard: the
  wait is of the same feed).
- All three append-only (UPDATE, DELETE, TRUNCATE refused; a DELETE only while amaze_delete_feed() deletes the row's own feed:
  each has a feed_id, so amaze_may_delete() needs no new branch). No foreign key on the feeds an array names: an old version
  may name a feed deleted since.
- amaze_delete_feed() (as 0048 left it), new version: refuses (dependent_objects_still_exist) while another feed's current
  version names the feed, and deletes the feed's own rows of the three tables.

No existing guard is loosened. Downgrade stops, naming 0049, while any row of the three exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
TABLES = ("feed_dependencies", "dependency_waits", "dependency_wait_closures")


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _swap(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"0049 expected exactly one: {old[:70]!r}"
    return text.replace(old, new)


def _delete_function_0048() -> str:
    return _module("0048")._delete_function_0048()


REFUSE_DEPENDED_ON = """    IF EXISTS (SELECT 1 FROM (SELECT DISTINCT ON (feed_id) feed_id, depends_on FROM feed_dependencies
                               ORDER BY feed_id, version DESC) cur
                WHERE cur.feed_id <> p_feed AND p_feed = ANY (cur.depends_on)) THEN
        RAISE EXCEPTION 'feed % has feeds that depend on it', p_feed USING ERRCODE = 'dependent_objects_still_exist';
    END IF;
"""


def _delete_function_0049() -> str:
    block = "".join(_module("0027")._delete_block(t, "feed_id = p_feed", t)
                    for t in ("dependency_wait_closures", "dependency_waits", "feed_dependencies"))
    text = _swap(_delete_function_0048(), "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n",
                 REFUSE_DEPENDED_ON + "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n")
    return _swap(text, "    DELETE FROM delivery_alerts WHERE", block + "    DELETE FROM delivery_alerts WHERE")


GUARDS = """
CREATE FUNCTION amaze_guard_feed_dependencies() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
    bad uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('amaze_feed_dependencies'));
    SELECT COALESCE(max(version), 0) INTO last_version FROM feed_dependencies WHERE feed_id = NEW.feed_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'feed dependencies: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.feed_id = ANY (NEW.depends_on) THEN
        RAISE EXCEPTION 'feed dependencies: a feed cannot depend on itself' USING ERRCODE = 'check_violation';
    END IF;
    IF cardinality(NEW.depends_on) <> (SELECT count(DISTINCT d) FROM unnest(NEW.depends_on) d) THEN
        RAISE EXCEPTION 'feed dependencies: a feed is named twice' USING ERRCODE = 'check_violation';
    END IF;
    SELECT d INTO bad FROM unnest(NEW.depends_on) d
     WHERE NOT EXISTS (SELECT 1 FROM feeds f WHERE f.id = d AND f.stage IN ('registered', 'paused')) LIMIT 1;
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'feed dependencies: % is not a registered feed', bad USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        WITH RECURSIVE cur AS (
            SELECT DISTINCT ON (feed_id) feed_id, depends_on FROM feed_dependencies ORDER BY feed_id, version DESC
        ), reach(id) AS (
            SELECT d FROM unnest(NEW.depends_on) d
            UNION
            SELECT nxt FROM cur JOIN reach ON cur.feed_id = reach.id CROSS JOIN LATERAL unnest(cur.depends_on) nxt
             WHERE cur.feed_id <> NEW.feed_id
        )
        SELECT 1 FROM reach WHERE id = NEW.feed_id) THEN
        RAISE EXCEPTION 'feed dependencies: feed % would depend on itself through a cycle', NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_dependency_wait() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.feed_id = ANY (NEW.waiting_on) THEN
        RAISE EXCEPTION 'dependency wait: a feed does not wait on itself' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM dependency_waits w WHERE w.feed_id = NEW.feed_id
                  AND NOT EXISTS (SELECT 1 FROM dependency_wait_closures c WHERE c.wait_id = w.id)) THEN
        RAISE EXCEPTION 'dependency wait: feed % already has an open wait', NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_dependency_wait_closure() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT feed_id FROM dependency_waits WHERE id = NEW.wait_id) IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'dependency wait closure: wait % is not of feed %', NEW.wait_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

GUARDED = (("feed_dependencies", "amaze_guard_feed_dependencies"), ("dependency_waits", "amaze_guard_dependency_wait"),
           ("dependency_wait_closures", "amaze_guard_dependency_wait_closure"))


def _id_created_feed(table: str) -> list:
    return [sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
            sa.Column("feed_id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{table}_feed_id_feeds")),
            sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))]


def upgrade() -> None:
    op.create_table(
        "feed_dependencies", *_id_created_feed("feed_dependencies"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("depends_on", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.UniqueConstraint("feed_id", "version", name=op.f("uq_feed_dependencies_feed_id_version")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_feed_dependencies_version")),
        sa.CheckConstraint("length(btrim(decided_by)) > 0", name=op.f("ck_feed_dependencies_decided_by")),
    )
    op.create_table(
        "dependency_waits", *_id_created_feed("dependency_waits"),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("waiting_on", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("cardinality(waiting_on) >= 1", name=op.f("ck_dependency_waits_waiting_on")),
    )
    op.create_table(
        "dependency_wait_closures", *_id_created_feed("dependency_wait_closures"),
        sa.Column("wait_id", sa.Uuid(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["wait_id"], ["dependency_waits.id"],
                                name=op.f("fk_dependency_wait_closures_wait_id_dependency_waits")),
        sa.UniqueConstraint("wait_id", name=op.f("uq_dependency_wait_closures_wait_id")),
        sa.CheckConstraint("reason IN ('dependencies_ready', 'business_date_over')",
                           name=op.f("ck_dependency_wait_closures_reason")),
        sa.CheckConstraint("length(btrim(detail)) > 0", name=op.f("ck_dependency_wait_closures_detail")),
    )
    op.execute(GUARDS)
    for table, function in GUARDED:
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
    for table in TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
        op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")
    op.execute(_delete_function_0049())


def downgrade() -> None:
    exists = " OR ".join(f"EXISTS (SELECT 1 FROM {t})" for t in TABLES)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF {exists} THEN
                RAISE EXCEPTION 'migration 0049 cannot be downgraded: there are feed dependency rows, which 0048 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0048())
    for table in reversed(TABLES):
        op.drop_table(table)
    for _table, function in GUARDED:
        op.execute(f"DROP FUNCTION {function}()")
