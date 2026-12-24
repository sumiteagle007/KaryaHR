"""Account selection when one email holds more than one sign-in role."""

from __future__ import annotations

from src.identity.service import account_choices, resolve_requested_role, selectable_account_roles


def test_elevated_roles_are_separate_accounts() -> None:
    roles = ["employee", "dept_head", "company_owner"]
    assert selectable_account_roles(roles) == ["company_owner", "dept_head"]
    assert [choice.label for choice in account_choices(roles)] == ["Owner", "Department Head"]
    assert resolve_requested_role(roles, None) is None
    assert resolve_requested_role(roles, "dept_head") == "dept_head"


def test_single_elevated_role_does_not_require_a_choice() -> None:
    assert selectable_account_roles(["employee", "hr_head"]) == ["hr_head"]
    assert resolve_requested_role(["employee", "hr_head"], None) == "hr_head"


def test_employee_only_account_stays_employee() -> None:
    assert selectable_account_roles(["employee"]) == ["employee"]
    assert resolve_requested_role(["employee"], None) == "employee"
