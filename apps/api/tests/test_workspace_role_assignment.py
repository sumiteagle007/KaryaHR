"""Workspace role assignment rules for Admin, HR, Owner, and Department Head."""

from __future__ import annotations

import pytest

from src.core.exceptions import ForbiddenError
from src.identity.rbac import (
    DEFAULT_ROLE_TEMPLATES,
    assert_can_assign_workspace_roles,
)


def _tpl(code: str):
    return next(template for template in DEFAULT_ROLE_TEMPLATES if template.code == code)


def test_hr_head_and_hr_executive_can_create_roles() -> None:
    templates = {template.code: template for template in DEFAULT_ROLE_TEMPLATES}
    for code in ("company_owner", "company_admin", "hr_head", "hr_executive"):
        assert "roles.view" in templates[code].permissions
        assert "roles.create" in templates[code].permissions


def test_hr_can_assign_manager_and_custom_employee_level_role() -> None:
    hr_head = _tpl("hr_head")
    manager = _tpl("reporting_manager")
    employee = _tpl("employee")
    assert_can_assign_workspace_roles(
        actor_role_codes={"hr_head"},
        actor_permissions=set(hr_head.permissions),
        target_role_code="reporting_manager",
        target_permissions=set(manager.permissions),
        target_is_system_template=True,
    )
    hr_executive = _tpl("hr_executive")
    custom_permissions = set(employee.permissions) & set(hr_executive.permissions)
    assert custom_permissions
    assert_can_assign_workspace_roles(
        actor_role_codes={"hr_executive"},
        actor_permissions=set(hr_executive.permissions),
        target_role_code="team_coach",
        target_permissions=custom_permissions,
        target_is_system_template=False,
    )


def test_owner_role_cannot_be_assigned() -> None:
    owner = _tpl("company_owner")
    with pytest.raises(ForbiddenError) as exc:
        assert_can_assign_workspace_roles(
            actor_role_codes={"company_owner"},
            actor_permissions=set(owner.permissions),
            target_role_code="company_owner",
            target_permissions=set(owner.permissions),
            target_is_system_template=True,
        )
    assert exc.value.code == "OWNER_ROLE_ASSIGNMENT_BLOCKED"


def test_hr_cannot_assign_owner_only_roles_or_payroll_custom_role() -> None:
    hr_head = _tpl("hr_head")
    with pytest.raises(ForbiddenError):
        assert_can_assign_workspace_roles(
            actor_role_codes={"hr_head"},
            actor_permissions=set(hr_head.permissions),
            target_role_code="company_admin",
            target_permissions=set(_tpl("company_admin").permissions),
            target_is_system_template=True,
        )
    with pytest.raises(ForbiddenError):
        assert_can_assign_workspace_roles(
            actor_role_codes={"hr_head"},
            actor_permissions=set(hr_head.permissions),
            target_role_code="payroll_clone",
            target_permissions=set(_tpl("payroll_admin").permissions),
            target_is_system_template=False,
        )


def test_employee_cannot_assign_workspace_roles() -> None:
    employee = _tpl("employee")
    with pytest.raises(ForbiddenError) as exc:
        assert_can_assign_workspace_roles(
            actor_role_codes={"employee"},
            actor_permissions=set(employee.permissions),
            target_role_code="team_leader",
            target_permissions=set(_tpl("team_leader").permissions),
            target_is_system_template=True,
        )
    assert exc.value.code == "ROLE_ASSIGNMENT_FORBIDDEN"
