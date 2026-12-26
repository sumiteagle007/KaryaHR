"""Tuple-based (permissions, data_scope) RBAC evaluator, 10 tenant templates & escalation guard."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from src.core.exceptions import ForbiddenError


class DataScope(StrEnum):
    """Supported data-level permission scopes (docs/02-architecture/03-rbac-permission-matrix.md)."""

    TENANT_ALL = "TENANT_ALL"
    SCOPED = "SCOPED"
    DEPT = "DEPT"
    SUB_TREE = "SUB_TREE"
    DIRECT = "DIRECT"
    SELF = "SELF"


# Permissions strictly reserved for Company Owner assignment (No-Privilege-Escalation Guard)
OWNER_RESTRICTED_PERMISSIONS: frozenset[str] = frozenset(
    {
        "emp.compensation.view",
        "emp.compensation.create",
        "emp.compensation.edit",
        "emp.compensation.approve",
        "emp.compensation.export",
        "payroll.run.view",
        "payroll.run.create",
        "payroll.run.edit",
        "payroll.run.approve",
        "payroll.run.export",
        "payroll.pre_disburse_unlock",
        "statutory.view",
        "statutory.edit",
        "statutory.approve",
        "statutory.export",
    }
)


@dataclass(frozen=True)
class RoleTemplate:
    code: str
    name: str
    default_scope: DataScope
    requires_mfa: bool
    permissions: tuple[str, ...]
    sensitive_flags: tuple[str, ...] = ()


# Company Admin grant. Department Head is department-scoped and cannot administer the tenant.
COMPANY_ADMIN_PERMISSIONS: tuple[str, ...] = (
    "billing.view", "billing.edit", "billing.export",
    "support_access.view", "support_access.create", "support_access.edit", "support_access.delete",
    "statutory.view",
    "org.view", "org.create", "org.edit", "org.delete",
    "roles.view", "roles.create", "roles.edit", "roles.delete",
    "workflows.view", "workflows.create", "workflows.edit", "workflows.delete",
    "emp.view", "emp.create", "emp.edit", "emp.export", "emp.delete",
    "attendance.view", "attendance.create", "attendance.edit", "attendance.export",
    "leave.view", "leave.create", "leave.edit", "leave.export",
    "expense.view", "expense.create", "expense.edit",
    "exit.view", "exit.edit", "exit.export",
    "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.export",
    "performance.view", "performance.cycle.manage",
    "ai.copilot.use", "ai.analytics.query", "ai.draft.confirm",
    "integrations.manage",
    "reports.view", "reports.export", "reports.custom.manage",
    "audit.view", "audit.export",
    "production.view", "production.create", "production.edit", "production.approve",
    "production.assign", "production.catalog", "production.catalog.global",
    "production.audit", "production.export",
)
DEPT_HEAD_PERMISSIONS: tuple[str, ...] = (
    "org.view",
    "emp.view", "emp.edit", "emp.export",
    "attendance.view", "attendance.edit", "attendance.approve", "attendance.export",
    "leave.view", "leave.approve", "leave.export",
    "expense.view", "expense.approve",
    "exit.view", "exit.approve",
    "recruitment.view", "recruitment.feedback",
    "performance.view", "performance.edit", "performance.approve",
    "ai.copilot.use", "ai.analytics.query",
    "reports.view", "reports.export",
    "production.view", "production.approve", "production.export",
)

# All 10 tenant role templates matching Deliverable 4 (Platform Super Admin is global is_platform_admin)
DEFAULT_ROLE_TEMPLATES: tuple[RoleTemplate, ...] = (
    RoleTemplate(
        code="company_owner",
        name="Company Owner",
        default_scope=DataScope.TENANT_ALL,
        requires_mfa=True,
        permissions=(
            "billing.view", "billing.edit", "billing.approve", "billing.export",
            "support_access.view", "support_access.create", "support_access.edit", "support_access.delete",
            "statutory.view", "statutory.edit", "statutory.approve", "statutory.export",
            "org.view", "org.create", "org.edit", "org.delete",
            "roles.view", "roles.create", "roles.edit", "roles.delete",
            "workflows.view", "workflows.create", "workflows.edit", "workflows.delete",
            "emp.view", "emp.create", "emp.edit", "emp.approve", "emp.export", "emp.delete",
            "emp.compensation.view", "emp.compensation.create", "emp.compensation.edit",
            "emp.compensation.approve", "emp.compensation.export",
            "attendance.view", "attendance.create", "attendance.edit", "attendance.approve", "attendance.export",
            "leave.view", "leave.create", "leave.edit", "leave.approve", "leave.export", "leave.delete",
            "payroll.run.view", "payroll.run.create", "payroll.run.edit", "payroll.run.approve",
            "payroll.run.export", "payroll.pre_disburse_unlock", "payroll.payslip.self",
            "tax.self.view", "tax.self.create", "tax.self.edit",
            "expense.view", "expense.create", "expense.edit", "expense.approve", "expense.export",
            "exit.view", "exit.create", "exit.edit", "exit.approve", "exit.export", "exit.self.resign",
            "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.approve",
            "recruitment.export", "recruitment.delete", "recruitment.feedback", "recruitment.referral",
            "performance.view", "performance.cycle.manage", "performance.edit", "performance.approve",
            "performance.export", "performance.feedback", "performance.self",
            "ai.copilot.use", "ai.analytics.query", "ai.draft.confirm",
            "integrations.manage", "integrations.finance.export",
            "reports.view", "reports.export", "reports.custom.manage",
            "audit.view", "audit.export",
            "production.view", "production.create", "production.edit", "production.approve",
            "production.assign", "production.catalog", "production.catalog.global",
            "production.audit", "production.export",
        ),
        sensitive_flags=(
            "emp.compensation.view",
            "emp.bank.view",
            "emp.statutory_ids.view",
            "payroll.run.view",
            "emp.documents.kyc",
            "emp.documents.tax_proofs",
        ),
    ),
    RoleTemplate(
        code="company_admin",
        name="Company Admin",
        default_scope=DataScope.TENANT_ALL,
        requires_mfa=True,
        # Explicitly excludes Payroll & Compensation by default (BUG-008 / D-006)
        permissions=COMPANY_ADMIN_PERMISSIONS,
        sensitive_flags=(),
    ),
    RoleTemplate(
        code="hr_head",
        name="HR Head",
        default_scope=DataScope.TENANT_ALL,
        requires_mfa=True,
        permissions=(
            "org.view", "org.create", "org.edit",
            "roles.view", "roles.create",
            "workflows.view", "workflows.create", "workflows.edit",
            "emp.view", "emp.create", "emp.edit", "emp.approve", "emp.export", "emp.delete",
            "emp.compensation.view", "emp.compensation.create", "emp.compensation.edit", "emp.compensation.export",
            "attendance.view", "attendance.create", "attendance.edit", "attendance.approve", "attendance.export",
            "leave.view", "leave.create", "leave.edit", "leave.approve", "leave.export",
            "payroll.run.view",
            "exit.view", "exit.create", "exit.edit", "exit.approve", "exit.export",
            "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.approve",
            "recruitment.export", "recruitment.delete",
            "performance.view", "performance.cycle.manage", "performance.edit",
            "performance.approve", "performance.export",
            "ai.copilot.use", "ai.analytics.query", "ai.draft.confirm",
            "reports.view", "reports.export", "reports.custom.manage",
            "audit.view",
            "production.view", "production.create", "production.edit", "production.approve",
            "production.assign", "production.catalog", "production.catalog.global",
            "production.audit", "production.export",
        ),
        sensitive_flags=("emp.compensation.view", "emp.bank.view", "emp.statutory_ids.view", "emp.documents.kyc"),
    ),
    RoleTemplate(
        code="hr_executive",
        name="HR Executive",
        default_scope=DataScope.SCOPED,
        requires_mfa=True,
        permissions=(
            "org.view",
            "roles.view", "roles.create",
            "emp.view", "emp.create", "emp.edit", "emp.export",
            "attendance.view", "attendance.create", "attendance.edit", "attendance.export",
            "leave.view", "leave.create", "leave.edit", "leave.export",
            "exit.view", "exit.create", "exit.edit",
            "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.export",
            "performance.view",
            "ai.copilot.use", "ai.analytics.query",
            "reports.view", "reports.export",
            "production.view", "production.export",
        ),
        sensitive_flags=("emp.statutory_ids.view", "emp.documents.kyc"),
    ),
    RoleTemplate(
        code="payroll_admin",
        name="Payroll Administrator",
        default_scope=DataScope.TENANT_ALL,
        requires_mfa=True,
        permissions=(
            "org.view",
            "statutory.view", "statutory.edit", "statutory.export",
            "emp.view", "emp.export",
            "emp.compensation.view", "emp.compensation.create", "emp.compensation.edit", "emp.compensation.export",
            "attendance.view", "attendance.edit", "attendance.export",
            "leave.view", "leave.export",
            "payroll.run.view", "payroll.run.create", "payroll.run.edit", "payroll.run.export",
            "expense.view", "expense.export",
            "exit.view", "exit.create", "exit.edit", "exit.export",
            "performance.view",
            "ai.copilot.use", "ai.analytics.query",
            "integrations.finance.export",
            "reports.view", "reports.export", "reports.custom.manage",
            "audit.view",
        ),
        sensitive_flags=(
            "emp.compensation.view",
            "emp.bank.view",
            "emp.statutory_ids.view",
            "payroll.run.view",
            "emp.documents.tax_proofs",
        ),
    ),
    RoleTemplate(
        code="finance_manager",
        name="Finance Manager",
        default_scope=DataScope.TENANT_ALL,
        requires_mfa=True,
        permissions=(
            "billing.view", "billing.export",
            "statutory.view", "statutory.approve", "statutory.export",
            "emp.view",
            "emp.compensation.view", "emp.compensation.approve", "emp.compensation.export",
            "attendance.view", "attendance.export",
            "leave.view", "leave.export",
            "payroll.run.view", "payroll.run.approve", "payroll.run.export",
            "expense.view", "expense.edit", "expense.approve", "expense.export",
            "exit.view", "exit.approve", "exit.export",
            "recruitment.view",
            "performance.view",
            "ai.copilot.use", "ai.analytics.query",
            "integrations.finance.export",
            "reports.view", "reports.export", "reports.custom.manage",
            "audit.view",
        ),
        sensitive_flags=(
            "emp.compensation.view",
            "emp.bank.view",
            "emp.statutory_ids.view",
            "payroll.run.view",
            "emp.documents.tax_proofs",
        ),
    ),
    RoleTemplate(
        code="dept_head",
        name="Department Head",
        default_scope=DataScope.DEPT,
        requires_mfa=True,
        permissions=DEPT_HEAD_PERMISSIONS,
    ),
    RoleTemplate(
        code="reporting_manager",
        name="Reporting Manager",
        default_scope=DataScope.SUB_TREE,
        requires_mfa=False,
        permissions=(
            "org.view",
            "emp.view",
            "attendance.view", "attendance.edit", "attendance.approve",
            "leave.view", "leave.approve", "leave.export",
            "expense.view", "expense.approve",
            "exit.view", "exit.approve",
            "recruitment.view", "recruitment.feedback",
            "performance.view", "performance.edit", "performance.approve",
            "ai.copilot.use", "ai.analytics.query",
            "reports.view", "reports.export",
            "production.view", "production.create", "production.edit", "production.approve",
            "production.assign", "production.catalog", "production.catalog.global",
            "production.audit", "production.export",
        ),
    ),
    RoleTemplate(
        code="team_leader",
        name="Team Leader",
        default_scope=DataScope.DIRECT,
        requires_mfa=False,
        permissions=(
            "org.view",
            "emp.view",
            "attendance.view", "attendance.approve",
            "leave.view", "leave.approve",
            "expense.view", "expense.approve",
            "exit.view",
            "recruitment.view", "recruitment.feedback",
            "performance.view", "performance.feedback",
            "ai.copilot.use",
            "reports.view",
            "production.view", "production.create", "production.edit", "production.approve",
            "production.assign", "production.catalog", "production.audit",
        ),
    ),
    RoleTemplate(
        code="employee",
        name="Employee",
        default_scope=DataScope.SELF,
        requires_mfa=False,
        permissions=(
            "org.view",
            "emp.view", "emp.edit",
            "attendance.view", "attendance.create",
            "leave.view", "leave.create", "leave.delete",
            "payroll.payslip.self",
            "tax.self.view", "tax.self.create", "tax.self.edit",
            "expense.view", "expense.create", "expense.edit",
            "exit.self.resign",
            "recruitment.referral",
            "performance.view", "performance.self",
            "ai.copilot.use",
            "reports.view",
            "production.view", "production.create",
        ),
        sensitive_flags=(),
    ),
)


@dataclass(frozen=True)
class RoleGrantTuple:
    """Single (role_permissions, data_scope) tuple evaluated atomically to prevent scope leaks."""

    role_code: str
    permissions: frozenset[str]
    sensitive_flags: frozenset[str]
    data_scope: DataScope
    scope_entity_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    scope_branch_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    scope_dept_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)


@dataclass(frozen=True)
class TargetResourceContext:
    """Target employee/record attributes used for data-scope verification."""

    target_membership_id: uuid.UUID | None = None
    target_entity_id: uuid.UUID | None = None
    target_branch_id: uuid.UUID | None = None
    target_dept_id: uuid.UUID | None = None
    is_direct_report: bool = False
    is_in_subtree: bool = False


def _scope_matches(
    grant: RoleGrantTuple,
    actor_membership_id: uuid.UUID,
    target: TargetResourceContext,
) -> bool:
    if grant.data_scope == DataScope.TENANT_ALL:
        return True
    if grant.data_scope == DataScope.SELF:
        return (
            target.target_membership_id is not None
            and target.target_membership_id == actor_membership_id
        )
    if grant.data_scope == DataScope.DIRECT:
        return target.is_direct_report
    if grant.data_scope == DataScope.SUB_TREE:
        return target.is_in_subtree or target.is_direct_report
    if grant.data_scope == DataScope.DEPT:
        return target.target_dept_id is not None and target.target_dept_id in grant.scope_dept_ids
    if grant.data_scope == DataScope.SCOPED:
        if grant.scope_entity_ids and target.target_entity_id not in grant.scope_entity_ids:
            return False
        if grant.scope_branch_ids and target.target_branch_id not in grant.scope_branch_ids:
            return False
        if grant.scope_dept_ids and target.target_dept_id not in grant.scope_dept_ids:
            return False
        return bool(grant.scope_entity_ids or grant.scope_branch_ids or grant.scope_dept_ids)
    return False


def has_capability_grant(
    grants: list[RoleGrantTuple],
    *,
    required_permission: str,
    required_sensitive_flag: str | None = None,
) -> bool:
    """Tuple-atomic route capability check (perm + sensitive_flag in the SAME grant tuple)."""
    for grant in grants:
        if required_permission not in grant.permissions:
            continue
        if required_sensitive_flag is not None and required_sensitive_flag not in grant.sensitive_flags:
            continue
        return True
    return False


def evaluate_tuple_permission(
    grants: list[RoleGrantTuple],
    *,
    actor_membership_id: uuid.UUID,
    required_permission: str,
    target: TargetResourceContext,
    required_sensitive_flag: str | None = None,
) -> bool:
    """Evaluate RBAC strictly per (role, scope) tuple so multi-role users never leak scopes."""
    for grant in grants:
        if required_permission not in grant.permissions:
            continue
        if required_sensitive_flag is not None and required_sensitive_flag not in grant.sensitive_flags:
            continue
        if _scope_matches(grant, actor_membership_id, target):
            return True
    return False


def assert_no_privilege_escalation(
    *,
    actor_role_codes: set[str],
    actor_permissions: set[str],
    target_permissions: set[str],
) -> None:
    """Enforce No-Privilege-Escalation Rule (BUG-006 / D-024)."""
    is_owner = "company_owner" in actor_role_codes
    if not is_owner:
        owner_only = target_permissions & OWNER_RESTRICTED_PERMISSIONS
        if owner_only:
            raise ForbiddenError(
                f"Only a Company Owner may grant restricted payroll/compensation permissions: "
                f"{', '.join(sorted(owner_only))}.",
                code="PRIVILEGE_ESCALATION_BLOCKED",
            )

    unheld = target_permissions - actor_permissions
    if unheld:
        raise ForbiddenError(
            f"You cannot grant permissions you do not hold: {', '.join(sorted(unheld))}.",
            code="PRIVILEGE_ESCALATION_BLOCKED",
        )


# Membership role assignment. Department Head cannot assign tenant-wide workspace roles.
WORKSPACE_ROLE_ASSIGNERS: frozenset[str] = frozenset(
    {
        "company_owner",
        "company_admin",
        "hr_head",
        "hr_executive",
    }
)
OWNER_ONLY_ASSIGNABLE_ROLES: frozenset[str] = frozenset(
    {
        "company_admin",
        "dept_head",
        "payroll_admin",
        "finance_manager",
    }
)
SYSTEM_ROLE_CODES: frozenset[str] = frozenset(template.code for template in DEFAULT_ROLE_TEMPLATES)


def assert_can_assign_workspace_roles(
    *,
    actor_role_codes: set[str],
    actor_permissions: set[str],
    target_role_code: str,
    target_permissions: set[str],
    target_is_system_template: bool,
) -> None:
    """Allow designated assigners to add or remove workspace roles, never Company Owner."""
    if not (actor_role_codes & WORKSPACE_ROLE_ASSIGNERS):
        raise ForbiddenError(
            "You do not have permission to assign workspace roles.",
            code="ROLE_ASSIGNMENT_FORBIDDEN",
        )

    code = target_role_code.strip().lower()
    if code == "employee":
        return
    if code == "company_owner":
        raise ForbiddenError(
            "Company Owner cannot be assigned as an additional workspace role.",
            code="OWNER_ROLE_ASSIGNMENT_BLOCKED",
        )
    if code in OWNER_ONLY_ASSIGNABLE_ROLES and "company_owner" not in actor_role_codes:
        raise ForbiddenError(
            "Only a Company Owner may assign that workspace role.",
            code="PRIVILEGE_ESCALATION_BLOCKED",
        )

    if target_is_system_template or code in SYSTEM_ROLE_CODES:
        is_owner = "company_owner" in actor_role_codes
        if not is_owner:
            owner_only = target_permissions & OWNER_RESTRICTED_PERMISSIONS
            if owner_only:
                raise ForbiddenError(
                    "Only a Company Owner may grant restricted payroll/compensation permissions: "
                    f"{', '.join(sorted(owner_only))}.",
                    code="PRIVILEGE_ESCALATION_BLOCKED",
                )
        return

    assert_no_privilege_escalation(
        actor_role_codes=actor_role_codes,
        actor_permissions=actor_permissions,
        target_permissions=target_permissions,
    )
