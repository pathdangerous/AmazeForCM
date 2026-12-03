"""A person can hold a cannot-map column: the onboarding event column_held (phase 7.30).

- ck_onboarding_events_event (0024, widened by 0028, 0032, 0040, 0041): the same names plus column_held. Nothing else
  changes: no table and no trigger. Downgrade stops, naming 0046, while a column_held event exists.

Revision ID: 0046
Revises: 0045
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


EVENTS_BEFORE = _module("0041").EVENTS_0041
EVENTS_0046 = (*EVENTS_BEFORE, "column_held")


def _swap(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_onboarding_events_event"), "onboarding_events", type_="check")
    op.create_check_constraint(op.f("ck_onboarding_events_event"), "onboarding_events",
                               f"event IN ({', '.join(repr(v) for v in values)})")


def upgrade() -> None:
    _swap(EVENTS_0046)


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM onboarding_events WHERE event = 'column_held') THEN
                RAISE EXCEPTION 'migration 0046 cannot be downgraded: there are column_held events, which 0045 cannot hold';
            END IF;
        END $$;
        """)
    _swap(EVENTS_BEFORE)
