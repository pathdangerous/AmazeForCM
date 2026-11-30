"""the exception_manager role: the three role CHECKs and the exception_fix approvers CHECK get a new version

Revision ID: 0043
Revises: 0042

Phase 7.26, T1 (plan: docs/plans/phase-7.26.md, assumptions 1, 8 and 13, and section 6).

- ck_proposals_known_roles, ck_approvals_role and ck_product_grants_known_role (0002, 0006) are re-created from ROLES, which now
  includes exception_manager.
- ck_proposals_exception_fix (0034): a waiver's approvers are (exception_manager, data_owner) or, as before, (data_steward,
  data_owner); a referral's are (exception_manager) or (data_steward). The old shape stays valid, so no row is rewritten
  (append-only) and a fix proposed before 7.26 is still decided by its steward.

No trigger or function is changed: trg_approvals_d_waiver_owner keys on the data_owner role and the exception_fix kind, and the
four-eyes guards compare people. Downgrade stops, naming 0043, while a proposal, an approval or a grant names exception_manager.
PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
OLD_ROLES = ("requester", "backend_team", "data_owner", "data_steward", "checker", "glossary_owner", "operations")
NEW_ROLES = (*OLD_ROLES, "exception_manager")


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _list(roles: tuple[str, ...]) -> str:
    return ", ".join(repr(r) for r in roles)


def _expressions(roles: tuple[str, ...]) -> dict[str, str]:
    return {
        "proposals": f"required_approver_roles <@ ARRAY[{_list(roles)}]::text[]",
        "approvals": f"role IN ({_list(roles)})",
        "product_grants": f"subject_type <> 'role' OR subject IN ({_list(roles)})",
    }


# Names as 0002 and 0006 made them (a fixed list: the offline --sql run has no connection to ask).
ROLE_CHECKS = {"proposals": "ck_proposals_known_roles", "approvals": "ck_approvals_role",
               "product_grants": "ck_product_grants_known_role"}


def _swap_role_checks(roles: tuple[str, ...]) -> None:
    for table, expression in _expressions(roles).items():
        name = ROLE_CHECKS[table]
        op.drop_constraint(op.f(name), table, type_="check")
        op.create_check_constraint(op.f(name), table, expression)


def _exception_fix(new: bool) -> str:
    old = _module("0034").EXCEPTION_FIX
    if not new:
        return old
    tail = ", false))"
    assert old.endswith(tail), "0043 expected 0034's EXCEPTION_FIX to end as read"
    added = (" OR (payload ->> 'action' = 'waive' AND required_approver_roles = ARRAY['exception_manager', 'data_owner']"
             "::text[]) OR (payload ->> 'action' = 'refer' AND required_approver_roles = ARRAY['exception_manager']::text[])")
    return old[: -len(tail)] + added + tail


def _swap_exception_fix(new: bool) -> None:
    op.drop_constraint(op.f("ck_proposals_exception_fix"), "proposals", type_="check")
    op.create_check_constraint(op.f("ck_proposals_exception_fix"), "proposals", _exception_fix(new))


def upgrade() -> None:
    _swap_role_checks(NEW_ROLES)
    _swap_exception_fix(True)


def downgrade() -> None:
    bind = op.get_bind()
    used = bind.execute(sa.text(
        "SELECT (SELECT count(*) FROM proposals WHERE 'exception_manager' = ANY(required_approver_roles)) "
        "+ (SELECT count(*) FROM approvals WHERE role = 'exception_manager') "
        "+ (SELECT count(*) FROM product_grants WHERE subject_type = 'role' AND subject = 'exception_manager')")).scalar_one()
    if used:
        raise RuntimeError(f"Downgrade of 0043 stops: {used} proposal, approval or grant rows name exception_manager")
    _swap_exception_fix(False)
    _swap_role_checks(OLD_ROLES)
