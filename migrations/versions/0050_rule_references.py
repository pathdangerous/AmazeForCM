"""rules.rule_references: a rule may read other feeds' released data

Revision ID: 0050
Revises: 0049

Phase 7.32b (plan: docs/plans/phase-7.32b.md). No model call. A rule may declare references, each {feed_code, element_key}:
the sandbox reads each as the table ref_<feed_code>_<element_key> (the element's values in that feed's latest released load,
read by code). The declaration is part of the approved rule, so it is stored the way the rule's SQL is:

- rules.rule_references jsonb NOT NULL DEFAULT '[]' (CHECK: an array). Adding a column with a constant default writes no
  row, so the rules guards do not fire.
- amaze_require_rule_matches_proposal() (as 0018 wrote it), new version: also refuses a row whose rule_references is not
  its approved proposal's payload `references` (a payload without the key reads as []). Nothing else in it changes.

No other guard changes. Downgrade stops, naming 0050, while a rules row declares a reference (0049 cannot hold it), then
puts 0018's function back. PostgreSQL 14 features only.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

_HEAD = """
CREATE OR REPLACE FUNCTION amaze_require_rule_matches_proposal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    p_feed uuid;
    p_payload jsonb;
    latest integer;
    f_stage text;
BEGIN
    SELECT feed_id, payload INTO p_feed, p_payload FROM proposals WHERE id = NEW.proposal_id;
    IF p_feed IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'rule: proposal % is for feed %, not %', NEW.proposal_id, COALESCE(p_feed::text, 'no feed'),
            NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    IF (p_payload ->> 'rule_key') IS DISTINCT FROM NEW.rule_key THEN
        RAISE EXCEPTION 'rule: proposal % is for rule %, not %', NEW.proposal_id,
            COALESCE(p_payload ->> 'rule_key', 'none'), NEW.rule_key USING ERRCODE = 'check_violation';
    END IF;
    IF (p_payload ->> 'sql') IS DISTINCT FROM NEW.sql THEN
        RAISE EXCEPTION 'rule: proposal % holds other SQL than the row', NEW.proposal_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF (p_payload ->> 'description') IS DISTINCT FROM NEW.description THEN
        RAISE EXCEPTION 'rule: proposal % holds another description than the row', NEW.proposal_id
            USING ERRCODE = 'check_violation';
    END IF;
"""

_REFERENCES = """
    IF COALESCE(p_payload -> 'references', '[]'::jsonb) IS DISTINCT FROM NEW.rule_references THEN
        RAISE EXCEPTION 'rule: proposal % holds other references than the row', NEW.proposal_id
            USING ERRCODE = 'check_violation';
    END IF;
"""

_TAIL = """
    SELECT max(version) INTO latest FROM rules WHERE feed_id = NEW.feed_id AND rule_key = NEW.rule_key;
    IF NEW.version IS DISTINCT FROM COALESCE(latest, 0) + 1 THEN
        RAISE EXCEPTION 'rule: version % of rule % is not the next one (%)', NEW.version, NEW.rule_key,
            COALESCE(latest, 0) + 1 USING ERRCODE = 'check_violation';
    END IF;
    SELECT stage INTO f_stage FROM feeds WHERE id = NEW.feed_id;
    IF f_stage IS DISTINCT FROM 'registered' THEN
        RAISE EXCEPTION 'rule: feed % is %, not registered', NEW.feed_id, COALESCE(f_stage, 'missing')
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    op.add_column("rules", sa.Column("rule_references", postgresql.JSONB(), nullable=False,
                                     server_default=sa.text("'[]'::jsonb")))
    op.create_check_constraint(op.f("ck_rules_references_array"), "rules", "jsonb_typeof(rule_references) = 'array'")
    op.execute(_HEAD + _REFERENCES + _TAIL)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM rules WHERE rule_references <> '[]'::jsonb) THEN
                RAISE EXCEPTION 'migration 0050 cannot be downgraded: a rule declares references, which 0049 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_HEAD + _TAIL)  # 0018's function, as it was
    op.drop_constraint(op.f("ck_rules_references_array"), "rules", type_="check")
    op.drop_column("rules", "rule_references")
