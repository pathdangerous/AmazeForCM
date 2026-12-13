"""run_events and sla_event_types.next_step: a run's times that were not recorded, and what to do next per event

Revision ID: 0060
Revises: 0059

Phase 7.40 (plan: docs/plans/phase-7.40.md, sections 2 and 3). No model call.

New (append-only: UPDATE, DELETE, TRUNCATE refused; a DELETE only while amaze_delete_feed() deletes the row's own feed):
- run_events: the two times of a run nothing recorded before (assumption 1): `arrival_checked` (step 12's outcome, once per
  load) and `dependent_told` (a feed that depends on this load's feed was told, once per load and dependent feed).
  trg_run_events_a_guard (amaze_guard_run_event()): the load exists and belongs to the row's feed.

Changed:
1. sla_event_types.next_step: what the person on call does next, seeded for the eight events, then NOT NULL and 1 to 300
   characters. The catalogue is append-only, so the migration disables trg_sla_event_types_append_only for its own UPDATE
   and enables it again in the same transaction (the table is locked ACCESS EXCLUSIVE by the ALTER meanwhile).
2. amaze_delete_feed() (as 0059 left it), new version: also deletes the feed's run_events, before its loads.

Downgrade stops, naming 0060, while a run_events row exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent

NEXT_STEPS = (
    ("waiting_for_file", "Call the provider's support team and ask when the file will be sent"),
    ("upstream_delayed", "Check the feed it waits for on Monitoring and chase that feed's provider; this feed loads when it "
                         "releases"),
    ("running_long", "Check the load on the feed's Loads section; call IT Operations if it has not moved"),
    ("wrong_format", "Ask the provider to resend in the agreed layout"),
    ("empty_file", "Ask the provider to resend the file with its data rows"),
    ("exceptions_over_tolerance", "Open the Exception manager; ask the provider for a fresh file if the errors are theirs"),
    ("load_failed", "Read the failure on the feed's Loads section and call IT Operations to rerun the load"),
    ("success", "Nothing to do: the load was released"),
)

GUARD = """
CREATE FUNCTION amaze_guard_run_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM loads WHERE id = NEW.load_id AND feed_id = NEW.feed_id) THEN
        RAISE EXCEPTION 'run event: load % is not a load of feed %', NEW.load_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delete_function_0059() -> str:
    return _module("0059")._delete_function_0059()


def _delete_function_0060() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0059()
    assert text.count(start) == 1, "0060 expected exactly one set_config line"
    return text.replace(start, start + _module("0027")._delete_block("run_events", "feed_id = p_feed", "run_events"))


def upgrade() -> None:
    op.create_table(
        "run_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("load_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f("fk_run_events_feed_id_feeds")),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"], name=op.f("fk_run_events_load_id_loads")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_run_events")),
        sa.CheckConstraint("event IN ('arrival_checked', 'dependent_told')", name=op.f("ck_run_events_event")),
        sa.CheckConstraint("jsonb_typeof(detail) = 'object'", name=op.f("ck_run_events_detail")),
        sa.CheckConstraint("event <> 'dependent_told' OR (detail ? 'feed_id' AND detail ? 'how')",
                           name=op.f("ck_run_events_dependent_told")),
    )
    op.create_index("ix_run_events_load_id", "run_events", ["load_id"])
    op.create_index("ix_run_events_feed_id", "run_events", ["feed_id"])
    op.create_index("uq_run_events_one_arrival_check", "run_events", ["load_id"], unique=True,
                    postgresql_where=sa.text("event = 'arrival_checked'"))
    op.execute("CREATE UNIQUE INDEX uq_run_events_one_told_per_dependent ON run_events (load_id, (detail ->> 'feed_id')) "
               "WHERE event = 'dependent_told'")
    op.execute(GUARD)
    op.execute("CREATE TRIGGER trg_run_events_a_guard BEFORE INSERT ON run_events FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_run_event()")
    op.execute("CREATE TRIGGER trg_run_events_append_only BEFORE UPDATE OR DELETE ON run_events "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute("CREATE TRIGGER trg_run_events_no_truncate BEFORE TRUNCATE ON run_events "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")

    # change 1: the seeded next step, written once by the migration itself
    op.add_column("sla_event_types", sa.Column("next_step", sa.Text(), nullable=True))
    op.execute("ALTER TABLE sla_event_types DISABLE TRIGGER trg_sla_event_types_append_only")
    for code, words in NEXT_STEPS:
        op.execute(sa.text("UPDATE sla_event_types SET next_step = :w WHERE code = :c").bindparams(w=words, c=code))
    op.execute("ALTER TABLE sla_event_types ENABLE TRIGGER trg_sla_event_types_append_only")
    op.alter_column("sla_event_types", "next_step", nullable=False)
    op.create_check_constraint(op.f("ck_sla_event_types_next_step"), "sla_event_types",
                               "length(btrim(next_step)) BETWEEN 1 AND 300")

    op.execute(_delete_function_0060())  # change 2


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM run_events) THEN
                RAISE EXCEPTION 'migration 0060 cannot be downgraded: there are run events, which 0059 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0059())
    op.drop_constraint(op.f("ck_sla_event_types_next_step"), "sla_event_types", type_="check")
    op.drop_column("sla_event_types", "next_step")
    op.drop_table("run_events")
    op.execute("DROP FUNCTION amaze_guard_run_event()")
