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

Downgrade stops, naming 0045, while a query_spec proposal or a query run exists. PostgreSQL 14 features only.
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


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM proposals WHERE kind = 'query_spec') OR EXISTS (SELECT 1 FROM query_runs) THEN
                RAISE EXCEPTION 'migration 0045 cannot be downgraded: there are query_spec proposals or query runs, '
                                'which 0044 cannot hold';
            END IF;
        END $$;
        """)
    op.drop_table("query_runs")
    op.drop_constraint(op.f("ck_proposals_names_a_query"), "proposals", type_="check")
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", _kinds_0038()))
