"""security_xref.invalid_reason, match_conflicts and their decisions: a security recognised by any identifier

Revision ID: 0056
Revises: 0055

Phase 7.37b (plan: docs/plans/phase-7.37b.md). No model call: matching is deterministic code. Rules 1 and 7 hold: a conflict
is held for a person, who decides it once; nothing is edited in place.

- security_xref.invalid_reason: NULL (valid, or a mnemonic with no check) or why the value failed its check. Adding a
  nullable column changes no trigger; the table stays append-only.
- match_conflicts: a record of a released load that was not mastered because its identifiers name more than one security
  (or a security another record of the load took): the record's values, what each matching step found (`pointed`), the
  internal IDs named (`options`, at least one, each a security) and whether a new security may be made (`new_allowed`: the
  record's provider id is no security's yet). One per load and row. Guard: a released load of the row's feed
  (amaze_guard_master_load(), 0055) and every option a security.
- match_conflict_decisions: one per conflict (unique): same_as one of its options, or new_security (an internal ID that is
  none of them, only where new_allowed), who decided. Guard: the conflict's feed, and the choice as above.
- Both are append-only and have a feed_id; amaze_delete_feed() (as 0055 left it), new version, deletes them first.

No existing guard is loosened. Downgrade stops, naming 0056, while a conflict, a decision or an invalid mark exists.
PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
CONFLICTS, DECISIONS = "match_conflicts", "match_conflict_decisions"
FEED_TABLES = (DECISIONS, CONFLICTS)  # children first


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delete_function_0055() -> str:
    return _module("0055")._delete_function_0055()


def _delete_function_0056() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0055()
    assert text.count(start) == 1, "0056 expected exactly one set_config line"
    block = "".join(_module("0027")._delete_block(t, "feed_id = p_feed", t) for t in FEED_TABLES)
    return text.replace(start, start + block)


OPTIONS_GUARD = """
CREATE FUNCTION amaze_guard_match_conflict() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    missing text;
BEGIN
    SELECT o INTO missing FROM unnest(NEW.options) AS o WHERE NOT EXISTS (SELECT 1 FROM securities s WHERE s.internal_id = o)
     LIMIT 1;
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'match conflict: % is not a security', missing USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

DECISION_GUARD = """
CREATE FUNCTION amaze_guard_match_conflict_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    c match_conflicts%ROWTYPE;
BEGIN
    SELECT * INTO c FROM match_conflicts WHERE id = NEW.conflict_id;
    IF c.feed_id IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'match conflict decision: conflict % is not of feed %', NEW.conflict_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.decision = 'same_as' AND NOT (NEW.internal_id = ANY (c.options)) THEN
        RAISE EXCEPTION 'match conflict decision: % is not a choice the conflict offered', NEW.internal_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.decision = 'new_security' AND (NEW.internal_id = ANY (c.options) OR NOT c.new_allowed) THEN
        RAISE EXCEPTION 'match conflict decision: a new security is not a choice the conflict offered'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def _append_only(table: str) -> None:
    op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")


def upgrade() -> None:
    op.add_column("security_xref", sa.Column("invalid_reason", sa.Text(), nullable=True))
    op.create_check_constraint(op.f("ck_security_xref_invalid_reason"), "security_xref",
                               "invalid_reason IS NULL OR length(btrim(invalid_reason)) > 0")
    op.create_table(
        CONFLICTS,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("load_id", sa.Uuid(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("record", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("pointed", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("options", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("new_allowed", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{CONFLICTS}")),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"], name=op.f(f"fk_{CONFLICTS}_load_id_loads")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{CONFLICTS}_feed_id_feeds")),
        sa.UniqueConstraint("load_id", "row_number", name=op.f(f"uq_{CONFLICTS}_load_id_row_number")),
        sa.CheckConstraint("row_number >= 1", name=op.f(f"ck_{CONFLICTS}_row_number")),
        sa.CheckConstraint("length(btrim(provider_id)) > 0", name=op.f(f"ck_{CONFLICTS}_provider_id")),
        sa.CheckConstraint("jsonb_typeof(record) = 'object'", name=op.f(f"ck_{CONFLICTS}_record")),
        sa.CheckConstraint("jsonb_typeof(pointed) = 'array'", name=op.f(f"ck_{CONFLICTS}_pointed")),
        sa.CheckConstraint("cardinality(options) >= 1", name=op.f(f"ck_{CONFLICTS}_options")),
    )
    op.create_table(
        DECISIONS,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("conflict_id", sa.Uuid(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("internal_id", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{DECISIONS}")),
        sa.ForeignKeyConstraint(["conflict_id"], [f"{CONFLICTS}.id"], name=op.f(f"fk_{DECISIONS}_conflict_id_{CONFLICTS}")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{DECISIONS}_feed_id_feeds")),
        sa.ForeignKeyConstraint(["internal_id"], ["securities.internal_id"],
                                name=op.f(f"fk_{DECISIONS}_internal_id_securities")),
        sa.UniqueConstraint("conflict_id", name=op.f(f"uq_{DECISIONS}_conflict_id")),
        sa.CheckConstraint("decision IN ('same_as', 'new_security')", name=op.f(f"ck_{DECISIONS}_decision")),
        sa.CheckConstraint("length(btrim(decided_by)) > 0", name=op.f(f"ck_{DECISIONS}_decided_by")),
    )
    op.execute(OPTIONS_GUARD)
    op.execute(DECISION_GUARD)
    op.execute(f"CREATE TRIGGER trg_{CONFLICTS}_a_guard BEFORE INSERT ON {CONFLICTS} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_master_load()")
    op.execute(f"CREATE TRIGGER trg_{CONFLICTS}_b_options BEFORE INSERT ON {CONFLICTS} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_match_conflict()")
    op.execute(f"CREATE TRIGGER trg_{DECISIONS}_a_guard BEFORE INSERT ON {DECISIONS} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_match_conflict_decision()")
    for table in FEED_TABLES:
        _append_only(table)
    op.execute(_delete_function_0056())


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM match_conflicts) OR EXISTS (SELECT 1 FROM match_conflict_decisions)
               OR EXISTS (SELECT 1 FROM security_xref WHERE invalid_reason IS NOT NULL) THEN
                RAISE EXCEPTION 'migration 0056 cannot be downgraded: there are match conflicts or invalid marks, which 0055 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0055())
    for table in FEED_TABLES:
        op.drop_table(table)
    op.execute("DROP FUNCTION amaze_guard_match_conflict_decision()")
    op.execute("DROP FUNCTION amaze_guard_match_conflict()")
    op.drop_constraint(op.f("ck_security_xref_invalid_reason"), "security_xref", type_="check")
    op.drop_column("security_xref", "invalid_reason")
