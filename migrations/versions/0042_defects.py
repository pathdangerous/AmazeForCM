"""defects, defect_events and defect_dismissals: the defect repository, its lifecycle and its current state

Revision ID: 0042
Revises: 0041

Phase 7.25, T1 (plan: docs/plans/phase-7.25.md, assumptions 1 to 7 and section 4).

- defects (new, append-only, no foreign key to feeds or products: it outlives its feed, like impact_records): one row per data
  defect, with a number (DEF-0001, from an identity column), its source (kind and ref), the feed and product it concerns (plain
  ids, with their codes copied in), the rule and element it is about, the severity it was raised with, its owner and who raised it.
- defect_events (new, append-only): the life of a defect. Its state is derived from the latest events (view defect_current).
- defect_dismissals (new, append-only): a suggested defect a person dismissed, for one source and marker.
- defect_current (new view): status, assignee, severity, updated_at and closed_at, from the latest events.
- amaze_guard_defect_event() and trg_defect_events_a_guard (BEFORE INSERT on defect_events): a defect is raised once and open;
  a status event follows open -> assigned -> in_progress -> fixed -> verified -> closed, or ends as rejected, duplicate (another
  defect) or wont_fix (a reason) from any open state; reopened takes fixed, verified or closed back to open; assigning and changing
  the severity need an open defect; and at most one defect is open per (source_kind, source_ref), for a raise and for a reopen.

amaze_delete_feed() is not touched: a deleted feed leaves its defects. No existing trigger or function is changed, no guard is
loosened. Downgrade stops, naming 0042, while any defect, event or dismissal exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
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


SOURCE_KINDS = ("exception_group", "drift_finding", "held_load", "failed_load", "pipeline_run", "delivery", "provider_referral",
                "recurring_pattern", "rule_failure", "manual")
SEVERITIES = ("critical", "high", "medium", "low")
EVENTS = ("raised", "assigned", "status", "comment", "severity", "linked", "reopened")
MOVES = ("assigned", "in_progress", "fixed", "verified", "closed", "rejected", "duplicate", "wont_fix")
OPEN = ("open", "assigned", "in_progress", "fixed", "verified")

CURRENT = """
CREATE VIEW defect_current AS
SELECT d.id, d.seq, d.number, d.title, d.source_kind, d.source_ref, d.feed_id, d.feed_code, d.product_id, d.product_code,
       d.rule_key, d.element_key, d.owner, d.created_by, d.created_at,
       (SELECT e.to_value FROM defect_events e WHERE e.defect_id = d.id AND e.event IN ('raised', 'status', 'reopened')
         ORDER BY e.seq DESC LIMIT 1) AS status,
       (SELECT e.to_value FROM defect_events e WHERE e.defect_id = d.id AND e.event = 'assigned'
         ORDER BY e.seq DESC LIMIT 1) AS assignee,
       COALESCE((SELECT e.to_value FROM defect_events e WHERE e.defect_id = d.id AND e.event = 'severity'
                  ORDER BY e.seq DESC LIMIT 1), d.severity) AS severity,
       (SELECT max(e.created_at) FROM defect_events e WHERE e.defect_id = d.id) AS updated_at,
       (SELECT e.created_at FROM defect_events e WHERE e.defect_id = d.id AND e.event = 'status' AND e.to_value = 'closed'
         ORDER BY e.seq DESC LIMIT 1) AS closed_at
  FROM defects d
"""

GUARD = f"""
CREATE FUNCTION amaze_guard_defect_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    d defects%ROWTYPE;
    cur_status text;
    cur_assignee text;
    cur_severity text;
    allowed boolean;
BEGIN
    SELECT * INTO d FROM defects WHERE id = NEW.defect_id;
    SELECT c.status, c.assignee, c.severity INTO cur_status, cur_assignee, cur_severity
      FROM defect_current c WHERE c.id = NEW.defect_id;

    IF NEW.event = 'raised' THEN
        IF cur_status IS NOT NULL THEN
            RAISE EXCEPTION 'defect %: already raised', d.number USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.to_value IS DISTINCT FROM 'open' OR NEW.from_value IS NOT NULL THEN
            RAISE EXCEPTION 'defect %: a defect is raised open', d.number USING ERRCODE = 'check_violation';
        END IF;
        PERFORM pg_advisory_xact_lock(hashtext('defect-source:' || d.source_kind || '|' || d.source_ref));
        IF EXISTS (SELECT 1 FROM defect_current o WHERE o.source_kind = d.source_kind AND o.source_ref = d.source_ref
                      AND o.id <> d.id AND o.status IN {OPEN!r}) THEN
            RAISE EXCEPTION 'defect %: another defect is already open on this source', d.number
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF cur_status IS NULL THEN
        RAISE EXCEPTION 'defect %: has not been raised', d.number USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.event = 'status' THEN
        IF NEW.from_value IS DISTINCT FROM cur_status THEN
            RAISE EXCEPTION 'defect %: status is %, not %', d.number, cur_status, COALESCE(NEW.from_value, 'null')
                USING ERRCODE = 'check_violation';
        END IF;
        allowed := (cur_status, NEW.to_value) IN (('open', 'assigned'), ('assigned', 'in_progress'), ('in_progress', 'fixed'),
                                                  ('fixed', 'verified'), ('verified', 'closed'))
                   OR (cur_status IN {OPEN!r} AND NEW.to_value IN ('rejected', 'duplicate', 'wont_fix'));
        IF allowed IS NOT TRUE THEN  -- NULL (a missing to_value) is a refusal too
            RAISE EXCEPTION 'defect %: the move % -> % is not allowed', d.number, cur_status, NEW.to_value
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.to_value = 'assigned' AND cur_assignee IS NULL THEN
            RAISE EXCEPTION 'defect %: assigned needs an assignee', d.number USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.to_value = 'wont_fix' AND (NEW.note IS NULL OR btrim(NEW.note) = '') THEN
            RAISE EXCEPTION 'defect %: wont_fix needs a reason', d.number USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.to_value = 'duplicate' AND (NEW.related_defect_id IS NULL OR NEW.related_defect_id = NEW.defect_id) THEN
            RAISE EXCEPTION 'defect %: a duplicate names another defect', d.number USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.event = 'reopened' THEN
        IF cur_status NOT IN ('fixed', 'verified', 'closed') THEN
            RAISE EXCEPTION 'defect %: a defect that is % cannot be reopened', d.number, cur_status
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.from_value IS DISTINCT FROM cur_status THEN
            RAISE EXCEPTION 'defect %: status is %, not %', d.number, cur_status, COALESCE(NEW.from_value, 'null')
                USING ERRCODE = 'check_violation';
        END IF;
        PERFORM pg_advisory_xact_lock(hashtext('defect-source:' || d.source_kind || '|' || d.source_ref));
        IF EXISTS (SELECT 1 FROM defect_current o WHERE o.source_kind = d.source_kind AND o.source_ref = d.source_ref
                      AND o.id <> d.id AND o.status IN {OPEN!r}) THEN
            RAISE EXCEPTION 'defect %: another defect is already open on this source', d.number
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.event = 'assigned' THEN
        IF cur_status NOT IN {OPEN!r} THEN
            RAISE EXCEPTION 'defect %: is %, so it cannot be assigned', d.number, cur_status USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.from_value IS DISTINCT FROM cur_assignee THEN
            RAISE EXCEPTION 'defect %: the assignee is %, not %', d.number, COALESCE(cur_assignee, 'nobody'),
                COALESCE(NEW.from_value, 'nobody') USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.to_value IS NULL OR btrim(NEW.to_value) = '' THEN
            RAISE EXCEPTION 'defect %: an assignment names a person', d.number USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.event = 'severity' THEN
        IF cur_status NOT IN {OPEN!r} THEN
            RAISE EXCEPTION 'defect %: is %, so its severity cannot change', d.number, cur_status
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.from_value IS DISTINCT FROM cur_severity THEN
            RAISE EXCEPTION 'defect %: the severity is %, not %', d.number, cur_severity, COALESCE(NEW.from_value, 'null')
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""


def _id_and_created() -> list[sa.Column]:
    return _module("0039")._id_and_created()


def _append_only(table: str) -> None:
    _module("0039")._append_only(table)


def _checks(table: str, checks: dict[str, str]) -> list[sa.CheckConstraint]:
    return [sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}")) for name, sql in checks.items()]


def upgrade() -> None:
    op.create_table(
        "defects",
        *_id_and_created(),
        sa.Column("seq", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("number", sa.Text(), sa.Computed("'DEF-' || CASE WHEN seq < 10000 THEN lpad(seq::text, 4, '0') ELSE seq::text END",
                                                   persisted=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=True),  # no foreign key: the defect outlives the feed
        sa.Column("feed_code", sa.Text(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("product_code", sa.Text(), nullable=True),
        sa.Column("rule_key", sa.Text(), nullable=True),
        sa.Column("element_key", sa.Text(), nullable=True),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("owner", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_defects")),
        sa.UniqueConstraint("seq", name=op.f("uq_defects_seq")),
        sa.UniqueConstraint("number", name=op.f("uq_defects_number")),
        *_checks("defects", {
            "source_kind": _in("source_kind", SOURCE_KINDS),
            "severity": _in("severity", SEVERITIES),
            "title": "length(btrim(title)) BETWEEN 1 AND 200",
            "source_ref": "length(btrim(source_ref)) > 0",
            "owner": "length(btrim(owner)) > 0",
            "created_by": "length(btrim(created_by)) > 0",
            "feed_code_with_feed": "feed_id IS NULL OR COALESCE(length(btrim(feed_code)) > 0, false)",
            "product_code_with_product": "product_id IS NULL OR COALESCE(length(btrim(product_code)) > 0, false)",
        }),
    )
    op.create_index("ix_defects_source", "defects", ["source_kind", "source_ref"])
    op.create_index("ix_defects_feed_id", "defects", ["feed_id"])
    _append_only("defects")

    op.create_table(
        "defect_events",
        *_id_and_created(),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("defect_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("from_value", sa.Text(), nullable=True),
        sa.Column("to_value", sa.Text(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("related_defect_id", sa.Uuid(), nullable=True),
        sa.Column("detail", sa.dialects.postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_defect_events")),
        sa.UniqueConstraint("seq", name=op.f("uq_defect_events_seq")),
        sa.ForeignKeyConstraint(["defect_id"], ["defects.id"], name=op.f("fk_defect_events_defect_id_defects")),
        sa.ForeignKeyConstraint(["related_defect_id"], ["defects.id"], name=op.f("fk_defect_events_related_defect_id")),
        *_checks("defect_events", {
            "event": _in("event", EVENTS),
            "actor": "length(btrim(actor)) > 0",
            "detail": "jsonb_typeof(detail) = 'object'",
            # what each event may carry as its new value
            "to_value": ("COALESCE((event IN ('comment', 'linked')) "
                         "OR (event = 'raised' AND to_value = 'open') OR (event = 'reopened' AND to_value = 'open') "
                         f"OR (event = 'status' AND {_in('to_value', MOVES)}) "
                         f"OR (event = 'severity' AND {_in('to_value', SEVERITIES)}) "
                         "OR (event = 'assigned' AND to_value IS NOT NULL), false)"),
        }),
    )
    op.create_index("ix_defect_events_defect_id", "defect_events", ["defect_id", "seq"])
    op.create_index("uq_defect_events_one_raised", "defect_events", ["defect_id"], unique=True,
                    postgresql_where=sa.text("event = 'raised'"))
    _append_only("defect_events")

    op.create_table(
        "defect_dismissals",
        *_id_and_created(),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("marker", sa.Text(), server_default="", nullable=False),
        sa.Column("dismissed_by", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_defect_dismissals")),
        sa.UniqueConstraint("source_kind", "source_ref", "marker", name=op.f("uq_defect_dismissals_source_kind_source_ref_marker")),
        *_checks("defect_dismissals", {
            "source_kind": _in("source_kind", SOURCE_KINDS),
            "source_ref": "length(btrim(source_ref)) > 0",
            "dismissed_by": "length(btrim(dismissed_by)) > 0",
        }),
    )
    _append_only("defect_dismissals")

    op.execute(CURRENT)
    op.execute(GUARD)
    op.execute("CREATE TRIGGER trg_defect_events_a_guard BEFORE INSERT ON defect_events FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_defect_event()")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM defects) OR EXISTS (SELECT 1 FROM defect_events) OR EXISTS (SELECT 1 FROM defect_dismissals) THEN
                RAISE EXCEPTION 'migration 0042 cannot be downgraded: there are defects, defect events or dismissals, '
                                'which 0041 cannot hold';
            END IF;
        END $$;
        """)
    op.execute("DROP VIEW defect_current")
    op.drop_table("defect_dismissals")
    op.drop_table("defect_events")
    op.execute("DROP FUNCTION amaze_guard_defect_event()")
    op.drop_table("defects")
