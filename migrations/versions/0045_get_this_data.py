"""get this data: query proposals, query runs and saved queries (phase 7.27)

Revision ID: 0045
Revises: 0044

Phase 7.27 (plan: docs/plans/phase-7.27.md, section 6). Built across tasks T2 to T4 as one file, because nothing is applied to
dev or Replit until the phase is pushed.

T2: a new proposal kind, `query_spec` (the QueryBuilderAgent's proposal, approved by the requester who asked): ck_proposals_kind
gets a new version (every old kind stays valid) and ck_proposals_names_a_query holds its shape (no feed, no requirement, a product
code, who asked, and the spec). No trigger, function or other constraint changes: the approvals guards already accept a
requester step on a proposal with no requirement (0010).

Downgrade stops, naming 0045, while a query_spec proposal exists. PostgreSQL 14 features only.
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


# Spelt out so that a missing or JSON-null field is false, never NULL (a CHECK that is NULL passes).
QUERY_SHAPE = (
    "kind <> 'query_spec' OR (feed_id IS NULL AND requirement_id IS NULL "
    "AND COALESCE(jsonb_typeof(payload -> 'product_code') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'product_code')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'asked_by') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'asked_by')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'spec') = 'object', false))")


def upgrade() -> None:
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", (*_kinds_0038(), "query_spec")))
    op.create_check_constraint(op.f("ck_proposals_names_a_query"), "proposals", QUERY_SHAPE)


def downgrade() -> None:
    used = op.get_bind().execute(sa.text("SELECT count(*) FROM proposals WHERE kind = 'query_spec'")).scalar_one()
    if used:
        raise RuntimeError(f"Downgrade of 0045 stops: {used} query_spec proposals exist, which 0044 cannot hold")
    op.drop_constraint(op.f("ck_proposals_names_a_query"), "proposals", type_="check")
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", _kinds_0038()))
