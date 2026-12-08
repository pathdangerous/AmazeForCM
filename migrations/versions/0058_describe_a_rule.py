"""describe a rule in words: the rule_spec proposal and the previews of its compiled SQL (phase 7.38)

Revision ID: 0058
Revises: 0057

Phase 7.38 (plan: docs/plans/phase-7.38.md, sections 3 and 9). One file built across T2 and T3, because nothing is applied to
dev or Replit until the phase is pushed. The only model call is the RuleBuilderAgent's; the SQL is written by code.

Changes to existing guards (nothing else changes):
- ck_proposals_kind: a new version, 0045's kinds plus `rule_spec` (every old kind stays valid).
- amaze_delete_feed(): a new version, 0057's plus one DELETE FROM rule_previews of the feed, first (before the fetches and the
  proposals the previews name).

New:
- ck_proposals_names_a_rule_spec: a rule_spec proposal has no feed column and no requirement; its payload names `feed_id`,
  `feed_code` and `asked_by` (non-blank strings) and `spec` (an object). Like 0045's query_spec, it has no feed_id, so it is
  in no feed's proposal lists and stays, with its logged call, when its feed is deleted.
- rule_previews (T3, owner's decision): one row per "Preview affected rows": who, the rule_spec proposal, the compiled SQL and
  its SHA-256, the spec, the file it ran on (the source_fetches row and the file's SHA-256) and the counts shown. Append-only
  (0002's amaze_refuse_update_delete, which 0027 lets amaze_delete_feed() pass through feed_id). Guard
  amaze_guard_rule_preview(): the proposal is a pending rule_spec of this feed, the user is its asker, the fetch is a fetched
  file of this feed, and sql_sha256 is the SHA-256 of sql.

Downgrade stops, naming 0058, while a rule_spec proposal or a preview exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0058"
down_revision = "0057"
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


def _kinds_0045() -> tuple[str, ...]:
    return (*_module("0045")._kinds_0038(), "query_spec")


# Spelt out so that a missing or JSON-null field is false, never NULL (a CHECK that is NULL passes).
RULE_SPEC_SHAPE = (
    "kind <> 'rule_spec' OR (feed_id IS NULL AND requirement_id IS NULL "
    "AND COALESCE(jsonb_typeof(payload -> 'feed_id') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'feed_id')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'feed_code') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'feed_code')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'asked_by') = 'string', false) "
    "AND COALESCE(length(btrim(payload ->> 'asked_by')) > 0, false) "
    "AND COALESCE(jsonb_typeof(payload -> 'spec') = 'object', false))")


PREVIEWS = "rule_previews"
HEX = "'^[0-9a-f]{64}$'"

PREVIEW_GUARD = """
CREATE FUNCTION amaze_guard_rule_preview() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    p proposals%ROWTYPE;
BEGIN
    SELECT * INTO p FROM proposals WHERE id = NEW.proposal_id;
    IF p.id IS NULL OR p.kind IS DISTINCT FROM 'rule_spec' OR (p.payload ->> 'feed_id') IS DISTINCT FROM NEW.feed_id::text THEN
        RAISE EXCEPTION 'rule_previews: % is not a rule_spec proposal of feed %', NEW.proposal_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF p.status IS DISTINCT FROM 'pending' THEN
        RAISE EXCEPTION 'rule_previews: rule_spec proposal % is %, not pending', p.id, p.status
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.user_id IS DISTINCT FROM (p.payload ->> 'asked_by') THEN
        RAISE EXCEPTION 'rule_previews: only the person who asked (%) previews rule_spec proposal %, not %',
            p.payload ->> 'asked_by', p.id, NEW.user_id USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM source_fetches f WHERE f.id = NEW.fetch_id AND f.feed_id = NEW.feed_id
                   AND f.outcome = 'fetched') THEN
        RAISE EXCEPTION 'rule_previews: % is not a fetched file of feed %', NEW.fetch_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.sql_sha256 IS DISTINCT FROM encode(sha256(convert_to(NEW.sql, 'UTF8')), 'hex') THEN
        RAISE EXCEPTION 'rule_previews: sql_sha256 is not the SHA-256 of sql' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def _delete_function_0057() -> str:
    return _module("0057")._delete_function_0057()


def _delete_function_0058() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0057()
    assert text.count(start) == 1, "0058 expected exactly one set_config line"
    return text.replace(start, start + _module("0027")._delete_block(PREVIEWS, "feed_id = p_feed", PREVIEWS))


def upgrade() -> None:
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", (*_kinds_0045(), "rule_spec")))
    op.create_check_constraint(op.f("ck_proposals_names_a_rule_spec"), "proposals", RULE_SPEC_SHAPE)

    op.create_table(
        PREVIEWS,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("sql_sha256", sa.Text(), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("fetch_id", sa.Uuid(), nullable=False),
        sa.Column("file_sha256", sa.Text(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("flagged", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{PREVIEWS}")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{PREVIEWS}_feed_id_feeds")),
        sa.ForeignKeyConstraint(["proposal_id"], ["proposals.id"], name=op.f(f"fk_{PREVIEWS}_proposal_id_proposals")),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"], name=op.f(f"fk_{PREVIEWS}_fetch_id_source_fetches")),
        sa.CheckConstraint("length(btrim(user_id)) > 0", name=op.f(f"ck_{PREVIEWS}_user_id")),
        sa.CheckConstraint("length(btrim(sql)) > 0", name=op.f(f"ck_{PREVIEWS}_sql")),
        sa.CheckConstraint(f"sql_sha256 ~ {HEX}", name=op.f(f"ck_{PREVIEWS}_sql_sha256")),
        sa.CheckConstraint(f"file_sha256 ~ {HEX}", name=op.f(f"ck_{PREVIEWS}_file_sha256")),
        sa.CheckConstraint("jsonb_typeof(spec) = 'object'", name=op.f(f"ck_{PREVIEWS}_spec")),
        sa.CheckConstraint("rows >= 0 AND flagged >= 0 AND flagged <= rows", name=op.f(f"ck_{PREVIEWS}_counts")),
    )
    op.create_index(op.f(f"ix_{PREVIEWS}_proposal_id"), PREVIEWS, ["proposal_id", "created_at"])
    op.execute(PREVIEW_GUARD)
    op.execute(f"CREATE TRIGGER trg_{PREVIEWS}_a_guard BEFORE INSERT ON {PREVIEWS} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_rule_preview()")
    op.execute(f"CREATE TRIGGER trg_{PREVIEWS}_append_only BEFORE UPDATE OR DELETE ON {PREVIEWS} "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute(f"CREATE TRIGGER trg_{PREVIEWS}_no_truncate BEFORE TRUNCATE ON {PREVIEWS} "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")
    op.execute(_delete_function_0058())


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM proposals WHERE kind = 'rule_spec') OR EXISTS (SELECT 1 FROM {PREVIEWS}) THEN
                RAISE EXCEPTION 'migration 0058 cannot be downgraded: there are rule_spec proposals or rule previews, which 0057 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0057())
    op.drop_table(PREVIEWS)
    op.execute("DROP FUNCTION amaze_guard_rule_preview()")
    op.drop_constraint(op.f("ck_proposals_names_a_rule_spec"), "proposals", type_="check")
    op.drop_constraint(op.f("ck_proposals_kind"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_kind"), "proposals", _in("kind", _kinds_0045()))
