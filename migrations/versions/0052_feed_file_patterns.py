"""feed_file_patterns, source_fetches.as_of_date: a drop-folder file name with a date in it

Revision ID: 0052
Revises: 0051

Phase 7.35 (plan: docs/plans/phase-7.35.md). No model call. A feed's file-name pattern is a person's setting, not an agent's
proposal; rule 7 holds: a change is a new version, never an edit in place.

- feed_file_patterns: one version of a drop-folder feed's pattern (pattern NULL: no pattern, the newest file is taken).
  trg_feed_file_patterns_a_guard needs version = the feed's previous version + 1 and a feed whose connector is 'dropzone'.
  Append-only (UPDATE, DELETE, TRUNCATE refused; a DELETE only while amaze_delete_feed() deletes the row's own feed: it has a
  feed_id, so amaze_may_delete() needs no new branch).
- source_fetches.as_of_date (date, nullable): the date in the name of the file a pattern took. Check: only on a fetched row.
  Adding a nullable column changes no trigger; the table stays append-only.
- amaze_delete_feed() (as 0049 left it), new version: also deletes the feed's feed_file_patterns rows.

No existing guard is loosened; no load trigger changes. Downgrade stops, naming 0052, while a pattern or an as-of date exists.
PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
TABLE = "feed_file_patterns"


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delete_function_0049() -> str:
    return _module("0049")._delete_function_0049()


def _delete_function_0052() -> str:
    old = "    DELETE FROM delivery_alerts WHERE"
    text = _delete_function_0049()
    assert text.count(old) == 1, "0052 expected exactly one delivery_alerts delete"
    return text.replace(old, _module("0027")._delete_block(TABLE, "feed_id = p_feed", TABLE) + old)


GUARD = """
CREATE FUNCTION amaze_guard_feed_file_pattern() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
BEGIN
    IF (SELECT connector FROM feeds WHERE id = NEW.feed_id) IS DISTINCT FROM 'dropzone' THEN
        RAISE EXCEPTION 'feed file pattern: feed % is not a drop-folder feed', NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(max(version), 0) INTO last_version FROM feed_file_patterns WHERE feed_id = NEW.feed_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'feed file pattern: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("pattern", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{TABLE}_feed_id_feeds")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.UniqueConstraint("feed_id", "version", name=op.f(f"uq_{TABLE}_feed_id_version")),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{TABLE}_version")),
        sa.CheckConstraint("pattern IS NULL OR length(btrim(pattern)) BETWEEN 1 AND 200", name=op.f(f"ck_{TABLE}_pattern")),
        sa.CheckConstraint("length(btrim(decided_by)) > 0", name=op.f(f"ck_{TABLE}_decided_by")),
    )
    op.execute(GUARD)
    op.execute(f"CREATE TRIGGER trg_{TABLE}_a_guard BEFORE INSERT ON {TABLE} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_feed_file_pattern()")
    op.execute(f"CREATE TRIGGER trg_{TABLE}_append_only BEFORE UPDATE OR DELETE ON {TABLE} "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute(f"CREATE TRIGGER trg_{TABLE}_no_truncate BEFORE TRUNCATE ON {TABLE} "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")
    op.add_column("source_fetches", sa.Column("as_of_date", sa.Date(), nullable=True))
    op.create_check_constraint(op.f("ck_source_fetches_as_of_only_fetched"), "source_fetches",
                               "as_of_date IS NULL OR outcome = 'fetched'")
    op.execute(_delete_function_0052())


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM {TABLE}) OR EXISTS (SELECT 1 FROM source_fetches WHERE as_of_date IS NOT NULL) THEN
                RAISE EXCEPTION 'migration 0052 cannot be downgraded: there are file patterns or as-of dates, which 0051 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0049())
    op.drop_constraint(op.f("ck_source_fetches_as_of_only_fetched"), "source_fetches", type_="check")
    op.drop_column("source_fetches", "as_of_date")
    op.drop_table(TABLE)
    op.execute("DROP FUNCTION amaze_guard_feed_file_pattern()")
