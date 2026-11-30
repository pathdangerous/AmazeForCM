"""impact_records: the impact of a change, who approved it, and who was told; and the event that records an overlap choice

Revision ID: 0041
Revises: 0040

Phase 7.23, T4 (plan: docs/plans/phase-7.23.md, section 4 and assumptions 8 and 19).

- impact_records (new, append-only, no foreign key: it outlives its feed, like profile_erasures): one row per change and feed, with a
  unique change_key (the kind, what the change came from, the feed). It is what makes "one notice per change per consumer" true
  (the second attempt finds the row and says nothing) and what the feed page's Impact tab lists. severity is breaking, changed or
  informational; approved_by is a person, or `system` for a load held or a delivery missing; detail is the items the panel showed.
  UPDATE, DELETE and TRUNCATE are refused. amaze_delete_feed() is not touched: a deleted feed leaves its records.
- ck_onboarding_events_event (0024, widened by 0028, 0032 and 0040): the 0040 names plus overlap_choice (a person's answer to
  "this data may already exist", written when the feed is created).

No trigger or function that exists is changed, no guard is loosened. Downgrade stops, naming 0041, while a record or an
overlap_choice event exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


EVENTS_0040 = _module("0040").EVENTS_0040
EVENTS_0041 = (*EVENTS_0040, "overlap_choice")
KINDS = ("column_added", "column_removed", "column_type_changed", "column_ignored", "column_waiting_for_glossary",
         "mapping_changed", "element_version_changed", "glossary_import", "new_code_version", "schedule_changed",
         "feed_paused", "feed_deleted", "load_held", "delivery_missing", "delivery_late")
SEVERITIES = ("informational", "changed", "breaking")


def _checks() -> list[sa.CheckConstraint]:
    def c(name: str, sql: str) -> sa.CheckConstraint:
        return sa.CheckConstraint(sql, name=op.f(f"ck_impact_records_{name}"))

    return [
        c("kind", _in("kind", KINDS)),
        c("severity", _in("severity", SEVERITIES)),
        c("change_key_present", "length(btrim(change_key)) > 0"),
        c("feed_code_present", "length(btrim(feed_code)) > 0"),
        c("product_code_present", "length(btrim(product_code)) > 0"),
        c("approved_by_present", "length(btrim(approved_by)) > 0"),
        c("summary_present", "length(btrim(summary)) > 0"),
        c("detail_is_object", "jsonb_typeof(detail) = 'object'"),
    ]


def upgrade() -> None:
    m39 = _module("0039")
    op.create_table(
        "impact_records",
        *m39._id_and_created(),
        sa.Column("change_key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),  # no foreign key: the record outlives the feed
        sa.Column("feed_code", sa.Text(), nullable=False),
        sa.Column("product_code", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("detail", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_impact_records")),
        sa.UniqueConstraint("change_key", name=op.f("uq_impact_records_change_key")),
        *_checks(),
    )
    op.create_index("ix_impact_records_feed_id", "impact_records", ["feed_id", "created_at"])
    m39._append_only("impact_records")
    op.drop_constraint(op.f("ck_onboarding_events_event"), "onboarding_events", type_="check")
    op.create_check_constraint(op.f("ck_onboarding_events_event"), "onboarding_events", _in("event", EVENTS_0041))


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM impact_records) OR EXISTS (SELECT 1 FROM onboarding_events WHERE event = 'overlap_choice') THEN
                RAISE EXCEPTION 'migration 0041 cannot be downgraded: there are impact records or overlap_choice events, '
                                'which 0040 cannot hold';
            END IF;
        END $$;
        """)
    op.drop_constraint(op.f("ck_onboarding_events_event"), "onboarding_events", type_="check")
    op.create_check_constraint(op.f("ck_onboarding_events_event"), "onboarding_events", _in("event", EVENTS_0040))
    op.drop_table("impact_records")
