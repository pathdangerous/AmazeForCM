"""onboarding_sessions.status: an onboarding can end as rejected

Revision ID: 0054
Revises: 0053

Phase 7.36d (plan: docs/plans/phase-7.36d.md). No model call. A rejected sign-off of a feed ends its open onboarding in the
same transaction (core/steps/s03_signoff.py). Only ck_onboarding_sessions_status changes: no trigger lists the statuses.

Downgrade stops, naming 0054, while a rejected onboarding exists. PostgreSQL 14 features only.
"""

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def _status_check(values: str) -> None:
    op.drop_constraint(op.f("ck_onboarding_sessions_status"), "onboarding_sessions", type_="check")
    op.create_check_constraint(op.f("ck_onboarding_sessions_status"), "onboarding_sessions", f"status IN ({values})")


def upgrade() -> None:
    _status_check("'active', 'done', 'rejected'")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM onboarding_sessions WHERE status = 'rejected') THEN
                RAISE EXCEPTION 'migration 0054 cannot be downgraded: there are rejected onboardings, which 0053 cannot hold';
            END IF;
        END $$;
        """)
    _status_check("'active', 'done'")
