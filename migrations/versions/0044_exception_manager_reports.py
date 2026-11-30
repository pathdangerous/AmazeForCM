"""reports: an exception manager has a report of their own

Revision ID: 0044
Revises: 0043

Phase 7.26 (plan: docs/plans/phase-7.26.md, assumption 14): ck_reports_subject_role (0035) allowed only data_owner and
data_steward. It is re-created with exception_manager as well, so the daily job can make the report of each person who holds
the role. No row is rewritten (the table is append-only) and no trigger or function changes: the version guard already keys on
(kind, subject, role, period).

Downgrade stops, naming 0044, while a report of an exception manager exists. PostgreSQL 14 features only.
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

NAME = "ck_reports_subject_role"  # as 0035 made it (op.f keeps the naming convention from prefixing it again)


def _swap(roles: str) -> None:
    op.drop_constraint(op.f(NAME), "reports", type_="check")
    op.create_check_constraint(op.f(NAME), "reports", f"subject_role IN ({roles})")


def upgrade() -> None:
    _swap("'data_owner', 'data_steward', 'exception_manager'")


def downgrade() -> None:
    used = op.get_bind().execute(sa.text("SELECT count(*) FROM reports WHERE subject_role = 'exception_manager'")).scalar_one()
    if used:
        raise RuntimeError(f"Downgrade of 0044 stops: {used} reports are of an exception manager, which 0043 cannot hold")
    _swap("'data_owner', 'data_steward'")
