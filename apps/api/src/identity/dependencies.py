"""FastAPI dependencies for JWT validation, auth_version revocation, RLS DB & tuple RBAC."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import TenantContext, activate_identity_rls, activate_tenant_rls, get_session_factory
from src.core.exceptions import ForbiddenError, UnauthorizedError
from src.core.redis import AuthVersionStore, get_auth_store
from src.core.security import decode_token
from src.identity.models import Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.rbac import (
    DEFAULT_ROLE_TEMPLATES,
    DataScope,
    RoleGrantTuple,
    TargetResourceContext,
    evaluate_tuple_permission,
    has_capability_grant,
)

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> TenantContext:
    """Validate Bearer JWT and enforce sub-second auth_version check via Redis."""
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Missing authentication credentials.")

    payload = decode_token(credentials.credentials, expected_type="access")
    identity_id = uuid.UUID(str(payload["sub"]))
    tenant_id = uuid.UUID(str(payload["tid"]))
    membership_id = uuid.UUID(str(payload["mid"]))
    token_av = int(payload["av"])
    support_grant_raw = payload.get("sgrant")
    support_grant_id = uuid.UUID(str(support_grant_raw)) if support_grant_raw else None
    role_raw = payload.get("role")
    active_role = str(role_raw).strip().lower() if role_raw else None

    # Sub-second revocation check against Redis auth_version. Fail closed if Redis is down.
    try:
        current_av = await auth_store.get_auth_version(tenant_id, identity_id)
        denied = await auth_store.is_access_jti_denied(str(payload.get("jti") or ""))
    except Exception as exc:
        raise UnauthorizedError(
            "Session store unavailable. Please sign in again.",
            code="SESSION_STORE_UNAVAILABLE",
        ) from exc

    if denied:
        raise UnauthorizedError(
            "Your session permissions were updated or revoked. Please sign in again.",
            code="SESSION_REVOKED",
        )
    if current_av is not None and current_av != token_av:
        raise UnauthorizedError(
            "Your session permissions were updated or revoked. Please sign in again.",
            code="SESSION_REVOKED",
        )

    return TenantContext(
        identity_id=identity_id,
        tenant_id=tenant_id,
        membership_id=membership_id,
        auth_version=token_av,
        support_grant_id=support_grant_id,
        active_role=active_role,
    )


async def get_optional_current_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> TenantContext | None:
    """Optional Bearer JWT validator used by MFA setup endpoints accepting challenge tokens."""
    if credentials is None or not credentials.credentials:
        return None
    return await get_current_context(credentials=credentials, auth_store=auth_store)


async def get_tenant_db(
    ctx: TenantContext = Depends(get_current_context),
) -> AsyncIterator[AsyncSession]:
    """Yield a transaction-scoped AsyncSession with FORCE RLS and Support Access DB guards.

    Callers must inject this with ``Depends(get_tenant_db, scope="function")`` so the
    transaction commits before the HTTP response is sent.
    """
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            await activate_identity_rls(session, identity_id=ctx.identity_id)
            await activate_tenant_rls(
                session,
                tenant_id=ctx.tenant_id,
                support_grant_id=ctx.support_grant_id,
            )
            if ctx.support_grant_id is not None:
                # BUG-110: Platform Super Admin consented support session (grant validated in activate_tenant_rls)
                sup_ident = (
                    await session.execute(select(Identity).where(Identity.id == ctx.identity_id))
                ).scalar_one_or_none()
                if (
                    sup_ident is None
                    or sup_ident.status != "active"
                    or not sup_ident.is_platform_admin
                ):
                    raise ForbiddenError(
                        "Invalid Platform Super Admin support identity.",
                        code="SUPPORT_ACCESS_INVALID",
                    )
                yield session
                return

            # Verify membership status & auth_version in DB as authoritative fallback
            stmt = select(TenantMembership).where(
                TenantMembership.id == ctx.membership_id,
                TenantMembership.tenant_id == ctx.tenant_id,
            )
            membership = (await session.execute(stmt)).scalar_one_or_none()
            if membership is None or membership.status != "active":
                raise UnauthorizedError("Membership is inactive or revoked.", code="MEMBERSHIP_INACTIVE")
            if membership.auth_version != ctx.auth_version:
                raise UnauthorizedError("Session revoked. Please sign in again.", code="SESSION_REVOKED")
            from src.platform.locks import assert_membership_access_allowed

            await assert_membership_access_allowed(
                session,
                tenant_id=ctx.tenant_id,
                membership_id=ctx.membership_id,
            )
            if ctx.active_role:
                assigned = (
                    await session.execute(
                        select(Role.id)
                        .join(
                            UserRoleAssignment,
                            (UserRoleAssignment.role_id == Role.id)
                            & (UserRoleAssignment.tenant_id == Role.tenant_id),
                        )
                        .where(
                            UserRoleAssignment.tenant_id == ctx.tenant_id,
                            UserRoleAssignment.membership_id == ctx.membership_id,
                            UserRoleAssignment.deleted_at.is_(None),
                            Role.code == ctx.active_role,
                            Role.deleted_at.is_(None),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if assigned is None:
                    raise UnauthorizedError(
                        "This account is no longer available. Please sign in again.",
                        code="ACCOUNT_REVOKED",
                    )
            yield session


async def load_actor_grants(
    session: AsyncSession,
    ctx: TenantContext,
) -> list[RoleGrantTuple]:
    """Load all (role, data_scope) tuples for the authenticated membership or active support grant."""
    if ctx.support_grant_id is not None:
        from src.platform.models import SupportAccessGrant

        grant = (
            await session.execute(
                select(SupportAccessGrant).where(
                    SupportAccessGrant.id == ctx.support_grant_id,
                    SupportAccessGrant.tenant_id == ctx.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if grant is None:
            return []
        admin_tpl = next(t for t in DEFAULT_ROLE_TEMPLATES if t.code == "company_admin")
        denied_write = {
            "payroll.run.approve",
            "payroll.run.edit",
            "payroll.pre_disburse_unlock",
            "emp.compensation.approve",
            "statutory.approve",
        }
        if grant.access_level == "read_only":
            ro_perms = frozenset(p for p in admin_tpl.permissions if p.endswith(".view"))
            return [
                RoleGrantTuple(
                    role_code="support_read_only",
                    permissions=ro_perms,
                    sensitive_flags=frozenset(),
                    data_scope=DataScope.TENANT_ALL,
                )
            ]
        write_perms = frozenset(p for p in admin_tpl.permissions if p not in denied_write)
        return [
            RoleGrantTuple(
                role_code="support_edit",
                permissions=write_perms,
                sensitive_flags=frozenset(),
                data_scope=DataScope.TENANT_ALL,
            )
        ]

    stmt = (
        select(UserRoleAssignment, Role)
        .join(
            Role,
            (Role.id == UserRoleAssignment.role_id)
            & (Role.tenant_id == UserRoleAssignment.tenant_id),
        )
        .where(
            UserRoleAssignment.tenant_id == ctx.tenant_id,
            UserRoleAssignment.membership_id == ctx.membership_id,
            UserRoleAssignment.deleted_at.is_(None),
            Role.deleted_at.is_(None),
        )
    )
    rows = (await session.execute(stmt)).all()
    grants: list[RoleGrantTuple] = []
    allowed_roles = {ctx.active_role, "employee"} if ctx.active_role else None
    for assignment, role in rows:
        if allowed_roles is not None and role.code not in allowed_roles:
            continue
        grants.append(
            RoleGrantTuple(
                role_code=role.code,
                permissions=frozenset(role.permissions_jsonb or []),
                sensitive_flags=frozenset(role.sensitive_flags_jsonb or []),
                data_scope=DataScope(assignment.data_scope),
                scope_entity_ids=frozenset(uuid.UUID(x) for x in (assignment.scope_entity_ids or [])),
                scope_branch_ids=frozenset(uuid.UUID(x) for x in (assignment.scope_branch_ids or [])),
                scope_dept_ids=frozenset(uuid.UUID(x) for x in (assignment.scope_dept_ids or [])),
            )
        )
    return grants


def compute_subordinate_ids(
    manager_by_emp_id: dict[uuid.UUID, uuid.UUID | None],
    actor_emp_id: uuid.UUID | None,
    *,
    max_depth: int = 15,
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Return (direct_report_ids, all_recursive_subtree_ids) cycle-safely up to max_depth."""
    if actor_emp_id is None:
        return set(), set()

    children_by_mgr: dict[uuid.UUID, list[uuid.UUID]] = {}
    for emp_id, mgr_id in manager_by_emp_id.items():
        if mgr_id is not None and emp_id != mgr_id:
            children_by_mgr.setdefault(mgr_id, []).append(emp_id)

    direct = set(children_by_mgr.get(actor_emp_id, []))
    subtree: set[uuid.UUID] = set()
    frontier = list(direct)
    depth = 0
    while frontier and depth < max_depth:
        next_frontier: list[uuid.UUID] = []
        for node in frontier:
            if node in subtree or node == actor_emp_id:
                continue
            subtree.add(node)
            next_frontier.extend(children_by_mgr.get(node, []))
        frontier = next_frontier
        depth += 1

    return direct, subtree


async def load_actor_reporting_sets(
    session: AsyncSession,
    ctx: TenantContext,
) -> tuple[uuid.UUID | None, set[uuid.UUID], set[uuid.UUID]]:
    """Load (actor_emp_id, direct_report_emp_ids, recursive_subtree_emp_ids) inside tenant RLS."""
    from src.employees.models import Employee

    emp_rows = (
        await session.execute(
            select(Employee.id, Employee.membership_id, Employee.manager_id).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).all()
    actor_emp_id: uuid.UUID | None = None
    mgr_map: dict[uuid.UUID, uuid.UUID | None] = {}
    for eid, mid, mgrid in emp_rows:
        mgr_map[eid] = mgrid
        if mid == ctx.membership_id:
            actor_emp_id = eid

    direct_ids, subtree_ids = compute_subordinate_ids(mgr_map, actor_emp_id)
    return actor_emp_id, direct_ids, subtree_ids


async def actor_can_access_employee(
    session: AsyncSession,
    ctx: TenantContext,
    employee: Any,
    permission: str,
) -> bool:
    """True when the actor may act on this employee for the given permission.

    Own records are visible whenever the actor holds the permission. Other
    employees require a matching (permission, data_scope) grant.
    """
    grants = await load_actor_grants(session, ctx)
    if not has_capability_grant(grants, required_permission=permission):
        return False
    actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    if actor_emp_id is not None and employee.id == actor_emp_id:
        return True
    target = build_employee_target_context(
        target_membership_id=employee.membership_id,
        target_entity_id=employee.legal_entity_id,
        target_branch_id=employee.branch_id,
        target_dept_id=employee.dept_id,
        target_emp_id=employee.id,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    return evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission=permission,
        target=target,
    )


async def list_visible_employee_ids(
    session: AsyncSession,
    ctx: TenantContext,
    permission: str,
) -> set[uuid.UUID]:
    """Return employee IDs the actor may see for ``permission`` inside the tenant."""
    from src.employees.models import Employee

    grants = await load_actor_grants(session, ctx)
    if not has_capability_grant(grants, required_permission=permission):
        return set()

    rows = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    visible: set[uuid.UUID] = set()
    for emp in rows:
        if actor_emp_id is not None and emp.id == actor_emp_id:
            visible.add(emp.id)
            continue
        target = build_employee_target_context(
            target_membership_id=emp.membership_id,
            target_entity_id=emp.legal_entity_id,
            target_branch_id=emp.branch_id,
            target_dept_id=emp.dept_id,
            target_emp_id=emp.id,
            direct_report_ids=direct_ids,
            subtree_ids=subtree_ids,
        )
        if evaluate_tuple_permission(
            grants,
            actor_membership_id=ctx.membership_id,
            required_permission=permission,
            target=target,
        ):
            visible.add(emp.id)
    return visible


def build_employee_target_context(
    *,
    target_membership_id: uuid.UUID | None,
    target_entity_id: uuid.UUID | None,
    target_branch_id: uuid.UUID | None,
    target_dept_id: uuid.UUID | None,
    target_emp_id: uuid.UUID | None,
    direct_report_ids: set[uuid.UUID],
    subtree_ids: set[uuid.UUID],
) -> TargetResourceContext:
    return TargetResourceContext(
        target_membership_id=target_membership_id,
        target_entity_id=target_entity_id,
        target_branch_id=target_branch_id,
        target_dept_id=target_dept_id,
        is_direct_report=target_emp_id is not None and target_emp_id in direct_report_ids,
        is_in_subtree=target_emp_id is not None and target_emp_id in subtree_ids,
    )


def require_permission(
    permission: str,
    *,
    sensitive_flag: str | None = None,
) -> Callable[..., Coroutine[Any, Any, TenantContext]]:
    """BUG-103: Tuple-atomic route capability gate (resource data-scope enforced on loaded target)."""

    async def _dependency(
        ctx: TenantContext = Depends(get_current_context),
        session: AsyncSession = Depends(get_tenant_db, scope="function"),
    ) -> TenantContext:
        grants = await load_actor_grants(session, ctx)
        allowed = has_capability_grant(
            grants,
            required_permission=permission,
            required_sensitive_flag=sensitive_flag,
        )
        if not allowed:
            raise ForbiddenError(f"Missing required permission: {permission}.")
        return ctx

    return _dependency


def require_any_permission(
    *permissions: str,
) -> Callable[..., Coroutine[Any, Any, TenantContext]]:
    """Route capability gate succeeding if the actor holds any one of the specified permissions."""

    async def _dependency(
        ctx: TenantContext = Depends(get_current_context),
        session: AsyncSession = Depends(get_tenant_db, scope="function"),
    ) -> TenantContext:
        grants = await load_actor_grants(session, ctx)
        if not any(has_capability_grant(grants, required_permission=p) for p in permissions):
            raise ForbiddenError(f"Missing required permission ({' or '.join(permissions)}).")
        return ctx

    return _dependency


def get_idempotency_key(idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> str | None:
    """Optional Idempotency-Key header extractor for mutating endpoints."""
    return idempotency_key
