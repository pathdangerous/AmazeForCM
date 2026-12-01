"""get this data: query proposals, query runs and saved queries (phase 7.27)

Revision ID: 0045
Revises: 0044

Phase 7.27 (plan: docs/plans/phase-7.27.md, section 6). Built across tasks T2 to T4 as one file, because nothing is applied to
dev or Replit until the phase is pushed.

T2: a new proposal kind, `query_spec` (the QueryBuilderAgent's proposal, approved by the requester who asked): ck_proposals_kind
gets a new version (every old kind stays valid) and ck_proposals_names_a_query holds its shape (no feed, no requirement, a product
code, who asked, and the spec). No trigger, function or other constraint changes: the approvals guards already accept a
requester step on a proposal with no requirement (0010).

T3: query_runs (new, append-only): one row per run of a consumer's query (the first page of a view, a CSV, an Excel file): who,
which product and release, the spec and its hash, the hash the agent proposed, rows and milliseconds. No foreign key: a run
outlives its product and feed (the 7.23 and 7.25 pattern); amaze_delete_feed() is untouched.

T4: saved_queries (a user's own saved query: owner, product), saved_query_versions (every version: name, spec, its hash, the
labels the columns had, the request and proposal it came from) and saved_query_events (an archive), all append-only; the view
saved_query_current (the latest version, and whether it is archived). A version is the previous one plus 1 and is written by the
owner while the query is not archived (amaze_guard_saved_query_version); an archive is the owner's, once (amaze_guard_saved_query_event
and a unique index). No foreign key to a product: a saved query outlives its product.

Downgrade stops, naming 0045, while a query_spec proposal, a query run or a saved query exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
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


def _kinds_0038() -> tuple[str, ...]:
    return (*_module("0038")._kinds_0034(), "glossary_import")


def _id_and_created() -> list[sa.Column]:
    return _module("0039")._id_and_created()


def _append_only(table: str) -> None:
    _module("0039")._append_only(table)


def _checks(table: str, checks: dict[str, str]) -> list[sa.CheckConstraint]:
    return [sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}")) for name, sql in checks.items()]


# Spelt out so that a missing or JSON-null field is false, never NULL (a CHECK that is NULL passes).
QUERY_SHAPE = (
    "kind <> 'query_spec' OR (feed_id IS NULL AND requirement_id IS NULL "
    "AND COALESCE(jsonb_typeof(payload -> 'product_code') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'product_code')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'asked_by') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'asked_by')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'spec') = 'object', false))")

HEX = "'^[0-9a-f]{64}$'"

VERSION_GUARD = """
CREATE FUNCTION amaze_guard_saved_query_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    owner text;
    latest integer;
BEGIN
    SELECT owner_id INTO owner FROM saved_queries WHERE id = NEW.saved_query_id;
    IF NEW.created_by IS DISTINCT FROM owner THEN
        RAISE EXCEPTION 'only the owner (%) writes a version of saved query %, not %', owner, NEW.saved_query_id, NEW.created_by
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM saved_query_events WHERE saved_query_id = NEW.saved_query_id AND event = 'archived') THEN
        RAISE EXCEPTION 'saved query % is archived: no version can follow', NEW.saved_query_id USING ERRCODE = 'check_violation';
    END IF;
    SELECT max(version) INTO latest FROM saved_query_versions WHERE saved_query_id = NEW.saved_query_id;
    IF NEW.version IS DISTINCT FROM COALESCE(latest, 0) + 1 THEN
        RAISE EXCEPTION 'version % of saved query % must be %', NEW.version, NEW.saved_query_id, COALESCE(latest, 0) + 1
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

EVENT_GUARD = """
CREATE FUNCTION amaze_guard_saved_query_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    owner text;
BEGIN
    SELECT owner_id INTO owner FROM saved_queries WHERE id = NEW.saved_query_id;
    IF NEW."by" IS DISTINCT FROM owner THEN
        RAISE EXCEPTION 'only the owner (%) archives saved query %, not %', owner, NEW.saved_query_id, NEW."by"
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

CURRENT = """
CREATE VIEW saved_query_current AS
SELECT q.id, q.owner_id, q.product_id, q.product_code, q.created_at, v.created_at AS updated_at, v.version, v.name, v.spec,
       v.spec_hash, v.labels,
       EXISTS (SELECT 1 FROM saved_query_events e WHERE e.saved_query_id = q.id AND e.event = 'archived') AS archived
  FROM saved_queries q
  JOIN LATERAL (SELECT * FROM saved_query_versions x WHERE x.saved_query_id = q.id ORDER BY x.version DESC LIMIT 1) v ON true
"""


def upgrade() -> None:
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", (*_kinds_0038(), "query_spec")))
    op.create_check_constraint(op.f("ck_proposals_names_a_query"), "proposals", QUERY_SHAPE)

    op.create_table(
        "query_runs",
        *_id_and_created(),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),  # no foreign key: the run outlives the product
        sa.Column("product_code", sa.Text(), nullable=False),
        sa.Column("load_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("spec", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("spec_hash", sa.Text(), nullable=False),
        sa.Column("proposed_spec_hash", sa.Text(), nullable=True),
        sa.Column("proposal_id", sa.Uuid(), nullable=True),
        sa.Column("saved_query_id", sa.Uuid(), nullable=True),
        sa.Column("saved_query_version", sa.Integer(), nullable=True),
        sa.Column("dropped", sa.dialects.postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        sa.Column("edited", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("rows_matched", sa.Integer(), nullable=False),
        sa.Column("rows_returned", sa.Integer(), nullable=False),
        sa.Column("ms", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_query_runs")),
        *_checks("query_runs", {
            "kind": "kind IN ('view', 'csv', 'xlsx')",
            "user_id": "length(btrim(user_id)) > 0",
            "spec": "jsonb_typeof(spec) = 'object'",
            "spec_hash": f"spec_hash ~ {HEX}",
            "proposed_spec_hash": f"proposed_spec_hash IS NULL OR COALESCE(proposed_spec_hash ~ {HEX}, false)",
            "saved_query_pair": "(saved_query_id IS NULL) = (saved_query_version IS NULL)",
            "rows": "rows_matched >= 0 AND rows_returned >= 0 AND rows_returned <= rows_matched",
            "ms": "ms >= 0",
        }),
    )
    op.create_index("ix_query_runs_product_code", "query_runs", ["product_code", "created_at"])
    op.create_index("ix_query_runs_saved_query_id", "query_runs", ["saved_query_id"],
                    postgresql_where=sa.text("saved_query_id IS NOT NULL"))
    _append_only("query_runs")

    op.create_table(
        "saved_queries",
        *_id_and_created(),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),  # no foreign key: the saved query outlives the product
        sa.Column("product_code", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_queries")),
        *_checks("saved_queries", {"owner_id": "length(btrim(owner_id)) > 0", "product_code": "length(btrim(product_code)) > 0"}),
    )
    op.create_index("ix_saved_queries_owner_id", "saved_queries", ["owner_id"])
    _append_only("saved_queries")

    op.create_table(
        "saved_query_versions",
        *_id_and_created(),
        sa.Column("saved_query_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("spec", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("spec_hash", sa.Text(), nullable=False),
        sa.Column("labels", sa.dialects.postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("request", sa.Text(), nullable=True),
        sa.Column("proposal_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_query_versions")),
        sa.ForeignKeyConstraint(["saved_query_id"], ["saved_queries.id"], name=op.f("fk_saved_query_versions_saved_query_id")),
        sa.UniqueConstraint("saved_query_id", "version", name=op.f("uq_saved_query_versions_saved_query_id_version")),
        *_checks("saved_query_versions", {
            "version": "version >= 1",
            "name": "length(btrim(name)) BETWEEN 1 AND 80",
            "spec": ("COALESCE(jsonb_typeof(spec) = 'object' AND jsonb_typeof(spec -> 'columns') = 'array' "
                     "AND jsonb_typeof(spec -> 'filters') = 'array' AND jsonb_typeof(spec -> 'sort') = 'array', false)"),
            "spec_hash": f"spec_hash ~ {HEX}",
            "labels": "jsonb_typeof(labels) = 'object'",
            "created_by": "length(btrim(created_by)) > 0",
        }),
    )
    _append_only("saved_query_versions")

    op.create_table(
        "saved_query_events",
        *_id_and_created(),
        sa.Column("saved_query_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_query_events")),
        sa.ForeignKeyConstraint(["saved_query_id"], ["saved_queries.id"], name=op.f("fk_saved_query_events_saved_query_id")),
        *_checks("saved_query_events", {"event": "event IN ('archived')", "by": "length(btrim(by)) > 0"}),
    )
    op.create_index("uq_saved_query_events_archived", "saved_query_events", ["saved_query_id"], unique=True,
                    postgresql_where=sa.text("event = 'archived'"))
    _append_only("saved_query_events")

    op.execute(VERSION_GUARD)
    op.execute("CREATE TRIGGER trg_saved_query_versions_a_guard BEFORE INSERT ON saved_query_versions FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_saved_query_version()")
    op.execute(EVENT_GUARD)
    op.execute("CREATE TRIGGER trg_saved_query_events_a_guard BEFORE INSERT ON saved_query_events FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_saved_query_event()")
    op.execute(CURRENT)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM proposals WHERE kind = 'query_spec') OR EXISTS (SELECT 1 FROM query_runs)
               OR EXISTS (SELECT 1 FROM saved_queries) THEN
                RAISE EXCEPTION 'migration 0045 cannot be downgraded: there are query_spec proposals, query runs or saved '
                                'queries, which 0044 cannot hold';
            END IF;
        END $$;
        """)
    op.execute("DROP VIEW saved_query_current")
    op.drop_table("saved_query_events")
    op.drop_table("saved_query_versions")
    op.drop_table("saved_queries")
    op.execute("DROP FUNCTION amaze_guard_saved_query_event()")
    op.execute("DROP FUNCTION amaze_guard_saved_query_version()")
    op.drop_table("query_runs")
    op.drop_constraint(op.f("ck_proposals_names_a_query"), "proposals", type_="check")
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", _kinds_0038()))
