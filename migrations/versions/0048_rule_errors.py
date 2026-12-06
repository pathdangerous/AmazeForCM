"""rule_errors: a rule that errors in a scheduled load is logged and the load is held, not failed

Revision ID: 0048
Revises: 0047

Phase 7.33b (plan: docs/plans/phase-7.33b.md). No model call.

- rule_errors (new): one rule of one scheduled load that raised or ran past the time limit (feed_id, load_id, rule_key, error,
  at); one row per load and rule key. Append-only: UPDATE, DELETE and TRUNCATE refused; a DELETE only while amaze_delete_feed()
  deletes the row's own feed (the table has a feed_id, so amaze_may_delete() needs no new branch).
  trg_rule_errors_a_guard: the load is a scheduled load of the same feed and still received (written while the engine runs it).
- amaze_guard_load_certification() (0019 G14, as 0034 left it), new version. The one check that changed is the outcome:
  before, released when score >= threshold, else held_consumers_warned; now held_consumers_warned whenever the load has a
  rule_errors row, whatever the score, and otherwise exactly as before. Why: a rule that did not run cannot vouch for the
  rows, so the score alone cannot release the load. Held above the threshold is allowed only with a rule error; released
  with a rule error is refused. Every other check (the load, the recounts, the score, the waived rows) is unchanged.
- amaze_delete_feed() (as 0047 left it) also deletes the feed's rule_errors, before its records and loads.

Downgrade stops, naming 0048, while a rule_errors row exists; otherwise it restores the 0034 certification function and the
0047 delete function. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _swap(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"0048 expected exactly one: {old[:70]!r}"
    return text.replace(old, new)


def _certification_0034() -> str:
    return _module("0034")._certification_0034()


def _certification_0048() -> str:
    return _swap(_certification_0034(),
                 "    fitting := CASE WHEN NEW.trust_score >= NEW.threshold THEN 'released' ELSE 'held_consumers_warned' END;\n",
                 "    fitting := CASE WHEN EXISTS (SELECT 1 FROM rule_errors WHERE load_id = NEW.load_id) THEN 'held_consumers_warned'\n"
                 "                    WHEN NEW.trust_score >= NEW.threshold THEN 'released' ELSE 'held_consumers_warned' END;\n")


def _delete_function_0047() -> str:
    return _module("0047")._delete_function_0047()


def _delete_function_0048() -> str:
    block = _module("0027")._delete_block("rule_errors", "feed_id = p_feed", "rule_errors")
    return _swap(_delete_function_0047(), "    DELETE FROM standard_records WHERE", block + "    DELETE FROM standard_records WHERE")


GUARD = """
CREATE FUNCTION amaze_guard_rule_error() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    l_feed uuid;
    l_status text;
    l_purpose text;
BEGIN
    SELECT feed_id, status, purpose INTO l_feed, l_status, l_purpose FROM loads WHERE id = NEW.load_id;
    IF l_feed IS DISTINCT FROM NEW.feed_id OR l_status IS DISTINCT FROM 'received'
       OR l_purpose IS DISTINCT FROM 'scheduled' THEN
        RAISE EXCEPTION 'rule_errors: load % is not a received scheduled load of feed %', NEW.load_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    op.create_table(
        "rule_errors",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("load_id", sa.Uuid(), nullable=False),
        sa.Column("rule_key", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rule_errors")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f("fk_rule_errors_feed_id_feeds")),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"], name=op.f("fk_rule_errors_load_id_loads")),
        sa.UniqueConstraint("load_id", "rule_key", name=op.f("uq_rule_errors_load_id_rule_key")),
        sa.CheckConstraint("length(btrim(rule_key)) > 0", name=op.f("ck_rule_errors_rule_key")),
        sa.CheckConstraint("length(btrim(error)) > 0", name=op.f("ck_rule_errors_error")),
    )
    op.execute(GUARD)
    op.execute("CREATE TRIGGER trg_rule_errors_a_guard BEFORE INSERT ON rule_errors "
               "FOR EACH ROW EXECUTE FUNCTION amaze_guard_rule_error()")
    op.execute("CREATE TRIGGER trg_rule_errors_append_only BEFORE UPDATE OR DELETE ON rule_errors "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute("CREATE TRIGGER trg_rule_errors_no_truncate BEFORE TRUNCATE ON rule_errors "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")
    op.execute(_certification_0048())
    op.execute(_delete_function_0048())


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM rule_errors) THEN
                RAISE EXCEPTION 'migration 0048 cannot be downgraded: there are rule errors, which 0047 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_certification_0034())
    op.execute(_delete_function_0047())
    op.drop_table("rule_errors")  # its triggers go with it
    op.execute("DROP FUNCTION amaze_guard_rule_error()")
