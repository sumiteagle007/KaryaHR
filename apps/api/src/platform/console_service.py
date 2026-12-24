"""Platform Console: workspace overview, access locks, roles, and safer deletion."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import TenantContext, activate_tenant_rls
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.core.redis import AuthVersionStore
from src.employees.models import Employee
from src.identity.models import AuditLog, Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.service import request_password_reset, write_audit_log
from src.platform.console_schemas import (
    PlatformActivityItem,
    PlatformDeletionResponse,
    PlatformOverviewResponse,
    PlatformOwnerSummary,
    PlatformPasswordResetResponse,
    PlatformPersonSummary,
    PlatformSessionResponse,
    PlatformWorkspaceDetail,
    PlatformWorkspaceSummary,
)
from src.platform.locks import (
    LOCK_SCOPE_EMPLOYEE,
    LOCK_SCOPE_OWNER,
    LOCK_SCOPE_WORKSPACE,
    active_person_lock,
    active_workspace_lock,
)
from src.platform.models import (
    PlatformAccessLock,
    PlatformAuditLog,
    PlatformWorkspaceDeletion,
    Subscription,
    SubscriptionPlan,
    Tenant,
)
from src.platform.takeout import export_tenant_data_takeout_zip

WORKSPACE_DELETION_RETENTION_DAYS = 30
ACTIVE_EMPLOYEE_STATUSES = frozenset({"probation", "active", "notice"})
INACTIVE_EMPLOYEE_STATUSES = frozenset({"exited"})
NO_LOGIN_MESSAGE = "This employee has no login to lock."


def _subscription_amount(plan: SubscriptionPlan | None, billed_seats: int) -> Decimal:
    if plan is None:
        return Decimal("0.00")
    extra = max(0, billed_seats - plan.included_seats)
    return (plan.base_fee_inr + (plan.pepm_inr * extra)).quantize(Decimal("0.01"))


async def write_platform_audit(
    session: AsyncSession,
    *,
    actor_identity_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    before_jsonb: dict[str, object] | None = None,
    after_jsonb: dict[str, object] | None = None,
    ip_address: str | None = None,
) -> None:
    session.add(
        PlatformAuditLog(
            actor_identity_id=actor_identity_id,
            tenant_id=tenant_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before_jsonb=before_jsonb,
            after_jsonb=after_jsonb,
            ip_address=ip_address,
        )
    )


async def build_platform_session(session: AsyncSession, identity_id: uuid.UUID) -> PlatformSessionResponse:
    identity = (
        await session.execute(select(Identity).where(Identity.id == identity_id))
    ).scalar_one()
    return PlatformSessionResponse(
        identity_id=identity.id,
        email=identity.email,
        full_name=identity.full_name,
        mfa_enabled=identity.mfa_enabled,
        server_time_utc=datetime.now(UTC),
    )


async def _role_codes_for_membership(
    session: AsyncSession, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> list[str]:
    rows = (
        await session.execute(
            select(Role.code)
            .join(
                UserRoleAssignment,
                (UserRoleAssignment.role_id == Role.id)
                & (UserRoleAssignment.tenant_id == Role.tenant_id),
            )
            .where(
                UserRoleAssignment.tenant_id == tenant_id,
                UserRoleAssignment.membership_id == membership_id,
                UserRoleAssignment.deleted_at.is_(None),
                Role.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    return list(rows)


async def _workspace_summary(session: AsyncSession, tenant: Tenant) -> PlatformWorkspaceSummary:
    await activate_tenant_rls(session, tenant_id=tenant.id)
    employees = (
        await session.execute(
            select(Employee).where(Employee.tenant_id == tenant.id, Employee.deleted_at.is_(None))
        )
    ).scalars().all()
    memberships = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant.id,
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    identities = {
        row.id: row
        for row in (
            await session.execute(
                select(Identity).where(Identity.id.in_([m.identity_id for m in memberships] or [uuid.uuid4()]))
            )
        ).scalars().all()
    }
    owners: list[PlatformOwnerSummary] = []
    locked_owner_count = 0
    for membership in memberships:
        codes = await _role_codes_for_membership(session, tenant.id, membership.id)
        if "company_owner" not in codes:
            continue
        ident = identities.get(membership.identity_id)
        person_lock = await active_person_lock(
            session, tenant_id=tenant.id, membership_id=membership.id
        )
        locked = person_lock is not None
        if locked:
            locked_owner_count += 1
        owners.append(
            PlatformOwnerSummary(
                membership_id=membership.id,
                identity_id=membership.identity_id,
                full_name=ident.full_name if ident else "Unknown",
                email=ident.email if ident else "",
                access_locked=locked,
            )
        )

    last_activity = (
        await session.execute(
            select(func.max(AuditLog.created_at)).where(AuditLog.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()

    subscription = (
        await session.execute(select(Subscription).where(Subscription.tenant_id == tenant.id))
    ).scalar_one_or_none()
    plan = None
    if subscription is not None:
        plan = (
            await session.execute(
                select(SubscriptionPlan).where(SubscriptionPlan.id == subscription.plan_id)
            )
        ).scalar_one_or_none()

    deletion = (
        await session.execute(
            select(PlatformWorkspaceDeletion).where(PlatformWorkspaceDeletion.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    workspace_locked = await active_workspace_lock(session, tenant.id) is not None
    display_status = "deleted" if tenant.deleted_at is not None else (
        "disabled" if workspace_locked else tenant.status
    )
    active_count = sum(1 for emp in employees if emp.status in ACTIVE_EMPLOYEE_STATUSES)
    inactive_count = sum(1 for emp in employees if emp.status in INACTIVE_EMPLOYEE_STATUSES)
    billed_seats = subscription.billed_seats if subscription else 0
    return PlatformWorkspaceSummary(
        tenant_id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        status=display_status,
        access_locked=workspace_locked,
        deletion_status=deletion.status if deletion and deletion.status != "cancelled" else None,
        plan_code=plan.code if plan else None,
        plan_name=plan.name if plan else None,
        billed_seats=billed_seats,
        subscription_amount_inr=_subscription_amount(plan, billed_seats),
        employee_active=active_count,
        employee_inactive=inactive_count,
        employee_all=len(employees),
        login_accounts=len(memberships),
        owners=owners,
        last_activity_at=last_activity,
        only_owner_locked=bool(owners) and locked_owner_count == len(owners),
    )


async def list_console_workspaces(session: AsyncSession) -> list[PlatformWorkspaceSummary]:
    tenants = (
        await session.execute(select(Tenant).order_by(Tenant.created_at.desc()))
    ).scalars().all()
    return [await _workspace_summary(session, tenant) for tenant in tenants]


async def build_console_overview(session: AsyncSession) -> PlatformOverviewResponse:
    workspaces = await list_console_workspaces(session)
    live = [ws for ws in workspaces if ws.status != "deleted"]
    return PlatformOverviewResponse(
        workspaces_total=len(live),
        workspaces_trial=sum(1 for ws in live if ws.status == "trial"),
        workspaces_active=sum(1 for ws in live if ws.status == "active"),
        workspaces_disabled=sum(1 for ws in live if ws.access_locked or ws.status == "disabled"),
        workspaces_deleted=sum(1 for ws in workspaces if ws.status == "deleted"),
        employees_active=sum(ws.employee_active for ws in live),
        employees_inactive=sum(ws.employee_inactive for ws in live),
        employees_all=sum(ws.employee_all for ws in live),
        login_accounts=sum(ws.login_accounts for ws in live),
        subscription_amount_inr=sum((ws.subscription_amount_inr for ws in live), Decimal("0.00")),
        workspaces=workspaces,
    )


async def get_workspace_detail(session: AsyncSession, tenant_id: uuid.UUID) -> PlatformWorkspaceDetail:
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise NotFoundError("Workspace not found.")
    summary = await _workspace_summary(session, tenant)
    await activate_tenant_rls(session, tenant_id=tenant.id)
    employees = (
        await session.execute(
            select(Employee).where(Employee.tenant_id == tenant.id, Employee.deleted_at.is_(None))
        )
    ).scalars().all()
    memberships = {
        m.id: m
        for m in (
            await session.execute(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tenant.id,
                    TenantMembership.deleted_at.is_(None),
                )
            )
        ).scalars().all()
    }
    people: list[PlatformPersonSummary] = []
    seen_memberships: set[uuid.UUID] = set()
    for emp in employees:
        membership = memberships.get(emp.membership_id) if emp.membership_id else None
        ident = None
        role_codes: list[str] = []
        lock = None
        if membership is not None:
            seen_memberships.add(membership.id)
            ident = (
                await session.execute(select(Identity).where(Identity.id == membership.identity_id))
            ).scalar_one_or_none()
            role_codes = await _role_codes_for_membership(session, tenant.id, membership.id)
            lock = await active_person_lock(
                session, tenant_id=tenant.id, membership_id=membership.id
            )
        people.append(
            PlatformPersonSummary(
                employee_id=emp.id,
                membership_id=membership.id if membership else None,
                identity_id=ident.id if ident else None,
                full_name=f"{emp.first_name} {emp.last_name}".strip(),
                email=emp.work_email,
                employee_status=emp.status,
                role_codes=role_codes,
                is_owner="company_owner" in role_codes,
                has_login=membership is not None,
                access_locked=lock is not None,
                lock_scope=lock.lock_scope if lock else None,
                lock_reason=lock.reason if lock else None,
                no_login_message=None if membership else NO_LOGIN_MESSAGE,
            )
        )
    for membership in memberships.values():
        if membership.id in seen_memberships:
            continue
        ident = (
            await session.execute(select(Identity).where(Identity.id == membership.identity_id))
        ).scalar_one_or_none()
        role_codes = await _role_codes_for_membership(session, tenant.id, membership.id)
        lock = await active_person_lock(session, tenant_id=tenant.id, membership_id=membership.id)
        people.append(
            PlatformPersonSummary(
                membership_id=membership.id,
                identity_id=membership.identity_id,
                full_name=ident.full_name if ident else "Unknown",
                email=ident.email if ident else "",
                role_codes=role_codes,
                is_owner="company_owner" in role_codes,
                has_login=True,
                access_locked=lock is not None,
                lock_scope=lock.lock_scope if lock else None,
                lock_reason=lock.reason if lock else None,
            )
        )
    roles = (
        await session.execute(
            select(Role).where(Role.tenant_id == tenant.id, Role.deleted_at.is_(None)).order_by(Role.name)
        )
    ).scalars().all()
    deletion = (
        await session.execute(
            select(PlatformWorkspaceDeletion).where(PlatformWorkspaceDeletion.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    return PlatformWorkspaceDetail(
        **summary.model_dump(),
        people=people,
        roles=[{"code": role.code, "name": role.name} for role in roles],
        retention_until=deletion.retention_until if deletion and deletion.status == "pending_retention" else None,
        export_completed_at=deletion.export_completed_at if deletion else None,
    )


async def list_console_activity(
    session: AsyncSession, *, limit: int = 100
) -> list[PlatformActivityItem]:
    items: list[PlatformActivityItem] = []
    platform_rows = (
        await session.execute(
            select(PlatformAuditLog).order_by(PlatformAuditLog.created_at.desc()).limit(limit)
        )
    ).scalars().all()
    tenant_names = {
        t.id: t.name
        for t in (await session.execute(select(Tenant))).scalars().all()
    }
    for platform_row in platform_rows:
        items.append(
            PlatformActivityItem(
                id=platform_row.id,
                source="platform",
                tenant_id=platform_row.tenant_id,
                tenant_name=tenant_names.get(platform_row.tenant_id) if platform_row.tenant_id else None,
                actor_identity_id=platform_row.actor_identity_id,
                action=platform_row.action,
                entity_type=platform_row.entity_type,
                entity_id=platform_row.entity_id,
                created_at=platform_row.created_at,
            )
        )
    tenants = (await session.execute(select(Tenant).where(Tenant.deleted_at.is_(None)))).scalars().all()
    for tenant in tenants:
        await activate_tenant_rls(session, tenant_id=tenant.id)
        logs = (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.tenant_id == tenant.id)
                .order_by(AuditLog.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        for audit_row in logs:
            items.append(
                PlatformActivityItem(
                    id=audit_row.id,
                    source="workspace",
                    tenant_id=tenant.id,
                    tenant_name=tenant.name,
                    actor_identity_id=audit_row.actor_identity_id,
                    action=audit_row.action,
                    entity_type=audit_row.entity_type,
                    entity_id=audit_row.entity_id,
                    created_at=audit_row.created_at,
                )
            )
    items.sort(key=lambda item: item.created_at, reverse=True)
    return items[:limit]


async def _bump_membership_session(
    session: AsyncSession,
    auth_store: AuthVersionStore,
    membership: TenantMembership,
) -> None:
    membership.auth_version += 1
    await auth_store.set_auth_version(membership.tenant_id, membership.identity_id, membership.auth_version)


async def _load_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None or tenant.deleted_at is not None:
        raise NotFoundError("Workspace not found.")
    return tenant


async def disable_workspace(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_identity_id: uuid.UUID,
    reason: str,
    auth_store: AuthVersionStore,
    ip_address: str | None = None,
) -> PlatformWorkspaceSummary:
    tenant = await _load_tenant(session, tenant_id)
    if await active_workspace_lock(session, tenant.id) is not None:
        raise ConflictError("This workspace is already disabled.", code="WORKSPACE_ALREADY_DISABLED")
    session.add(
        PlatformAccessLock(
            lock_scope=LOCK_SCOPE_WORKSPACE,
            tenant_id=tenant.id,
            reason=reason.strip(),
            locked_by_identity_id=actor_identity_id,
        )
    )
    await session.flush()
    await activate_tenant_rls(session, tenant_id=tenant.id)
    memberships = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == tenant.id,
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for membership in memberships:
        await _bump_membership_session(session, auth_store, membership)
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.disabled",
        entity_type="tenant",
        entity_id=tenant.id,
        tenant_id=tenant.id,
        after_jsonb={"reason": reason.strip()},
        ip_address=ip_address,
    )
    await write_audit_log(
        session=session,
        tenant_id=tenant.id,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.disabled",
        entity_type="tenant",
        entity_id=tenant.id,
        after_jsonb={"reason": reason.strip()},
        ip_address=ip_address,
    )
    return await _workspace_summary(session, tenant)


async def enable_workspace(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_identity_id: uuid.UUID,
    auth_store: AuthVersionStore,
    ip_address: str | None = None,
) -> PlatformWorkspaceSummary:
    tenant = await _load_tenant(session, tenant_id)
    lock = await active_workspace_lock(session, tenant.id)
    if lock is None:
        raise ConflictError("This workspace is not disabled.", code="WORKSPACE_NOT_DISABLED")
    lock.unlocked_at = datetime.now(UTC)
    lock.unlocked_by_identity_id = actor_identity_id
    await session.flush()
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.enabled",
        entity_type="tenant",
        entity_id=tenant.id,
        tenant_id=tenant.id,
        ip_address=ip_address,
    )
    await activate_tenant_rls(session, tenant_id=tenant.id)
    await write_audit_log(
        session=session,
        tenant_id=tenant.id,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.enabled",
        entity_type="tenant",
        entity_id=tenant.id,
        ip_address=ip_address,
    )
    _ = auth_store
    return await _workspace_summary(session, tenant)


async def _load_membership(
    session: AsyncSession, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> TenantMembership:
    await activate_tenant_rls(session, tenant_id=tenant_id)
    membership = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.id == membership_id,
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise NotFoundError("Workspace membership not found.")
    return membership


async def disable_person_access(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    lock_scope: str,
    actor_identity_id: uuid.UUID,
    reason: str,
    auth_store: AuthVersionStore,
    employee_id: uuid.UUID | None = None,
    ip_address: str | None = None,
) -> PlatformPersonSummary:
    await _load_tenant(session, tenant_id)
    membership = await _load_membership(session, tenant_id, membership_id)
    role_codes = await _role_codes_for_membership(session, tenant_id, membership.id)
    if lock_scope == LOCK_SCOPE_OWNER and "company_owner" not in role_codes:
        raise ValidationError("That membership is not a workspace owner.")
    if lock_scope == LOCK_SCOPE_EMPLOYEE and "company_owner" in role_codes:
        raise ValidationError("Use owner access disable for a Company Owner.")
    existing = await active_person_lock(session, tenant_id=tenant_id, membership_id=membership.id)
    if existing is not None:
        raise ConflictError("This person's access is already disabled.", code="PERSON_ALREADY_DISABLED")
    session.add(
        PlatformAccessLock(
            lock_scope=lock_scope,
            tenant_id=tenant_id,
            membership_id=membership.id,
            identity_id=membership.identity_id,
            employee_id=employee_id,
            reason=reason.strip(),
            locked_by_identity_id=actor_identity_id,
        )
    )
    await session.flush()
    await _bump_membership_session(session, auth_store, membership)
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action=f"platform.{lock_scope}.disabled",
        entity_type="tenant_membership",
        entity_id=membership.id,
        tenant_id=tenant_id,
        after_jsonb={"reason": reason.strip(), "lock_scope": lock_scope},
        ip_address=ip_address,
    )
    detail = await get_workspace_detail(session, tenant_id)
    match = next((p for p in detail.people if p.membership_id == membership.id), None)
    if match is None:
        raise NotFoundError("Person not found in workspace.")
    return match


async def enable_person_access(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    lock_scope: str,
    actor_identity_id: uuid.UUID,
    ip_address: str | None = None,
) -> PlatformPersonSummary:
    await _load_tenant(session, tenant_id)
    membership = await _load_membership(session, tenant_id, membership_id)
    lock = (
        await session.execute(
            select(PlatformAccessLock).where(
                PlatformAccessLock.tenant_id == tenant_id,
                PlatformAccessLock.membership_id == membership.id,
                PlatformAccessLock.lock_scope == lock_scope,
                PlatformAccessLock.unlocked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if lock is None:
        raise ConflictError("This person's access is not disabled.", code="PERSON_NOT_DISABLED")
    lock.unlocked_at = datetime.now(UTC)
    lock.unlocked_by_identity_id = actor_identity_id
    await session.flush()
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action=f"platform.{lock_scope}.enabled",
        entity_type="tenant_membership",
        entity_id=membership.id,
        tenant_id=tenant_id,
        ip_address=ip_address,
    )
    detail = await get_workspace_detail(session, tenant_id)
    match = next((p for p in detail.people if p.membership_id == membership.id), None)
    if match is None:
        raise NotFoundError("Person not found in workspace.")
    return match


async def disable_employee_login(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    actor_identity_id: uuid.UUID,
    reason: str,
    auth_store: AuthVersionStore,
    ip_address: str | None = None,
) -> PlatformPersonSummary:
    await _load_tenant(session, tenant_id)
    await activate_tenant_rls(session, tenant_id=tenant_id)
    employee = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if employee is None:
        raise NotFoundError("Employee not found.")
    if employee.membership_id is None:
        raise ValidationError(NO_LOGIN_MESSAGE, code="EMPLOYEE_HAS_NO_LOGIN")
    return await disable_person_access(
        session,
        tenant_id=tenant_id,
        membership_id=employee.membership_id,
        lock_scope=LOCK_SCOPE_EMPLOYEE,
        actor_identity_id=actor_identity_id,
        reason=reason,
        auth_store=auth_store,
        employee_id=employee.id,
        ip_address=ip_address,
    )


async def request_console_password_reset(
    session: AsyncSession,
    *,
    identity_id: uuid.UUID,
    actor_identity_id: uuid.UUID,
    auth_store: AuthVersionStore,
    ip_address: str | None = None,
) -> PlatformPasswordResetResponse:
    identity = (
        await session.execute(
            select(Identity).where(Identity.id == identity_id, Identity.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if identity is None:
        raise NotFoundError("Login account not found.")
    if identity.is_platform_admin:
        raise ForbiddenError("Platform owner passwords cannot be reset from the console.")
    result = await request_password_reset(
        session=session,
        auth_store=auth_store,
        email=identity.email,
        client_ip=ip_address or "unknown",
    )
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.password_reset.requested",
        entity_type="identity",
        entity_id=identity.id,
        ip_address=ip_address,
    )
    return PlatformPasswordResetResponse(status=result.status, message=result.message)


async def change_membership_roles(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    role_codes: list[str],
    actor_identity_id: uuid.UUID,
    auth_store: AuthVersionStore,
    ip_address: str | None = None,
) -> PlatformPersonSummary:
    await _load_tenant(session, tenant_id)
    membership = await _load_membership(session, tenant_id, membership_id)
    requested = sorted({code.strip().lower() for code in role_codes if code.strip()} | {"employee"})
    current = await _role_codes_for_membership(session, tenant_id, membership.id)
    if "company_owner" in current and "company_owner" not in requested:
        owners = 0
        memberships = (
            await session.execute(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for other in memberships:
            codes = await _role_codes_for_membership(session, tenant_id, other.id)
            if "company_owner" in codes:
                owners += 1
        if owners <= 1:
            raise ValidationError("A workspace must keep at least one Company Owner.")
    roles = (
        await session.execute(
            select(Role).where(
                Role.tenant_id == tenant_id,
                Role.code.in_(requested),
                Role.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    found = {role.code for role in roles}
    if found != set(requested):
        missing = sorted(set(requested) - found)
        raise ValidationError(f"Unknown role code(s): {', '.join(missing)}.")

    existing = (
        await session.execute(
            select(UserRoleAssignment).where(
                UserRoleAssignment.tenant_id == tenant_id,
                UserRoleAssignment.membership_id == membership.id,
            )
        )
    ).scalars().all()
    by_role_id = {row.role_id: row for row in existing}
    wanted_ids = {role.id for role in roles}
    now = datetime.now(UTC)
    for assignment in existing:
        if assignment.role_id not in wanted_ids and assignment.deleted_at is None:
            assignment.deleted_at = now
    for role in roles:
        current_row = by_role_id.get(role.id)
        if current_row is None:
            session.add(
                UserRoleAssignment(
                    tenant_id=tenant_id,
                    membership_id=membership.id,
                    role_id=role.id,
                    data_scope="TENANT_ALL" if role.code != "employee" else "SELF",
                    created_by=actor_identity_id,
                    updated_by=actor_identity_id,
                )
            )
        elif current_row.deleted_at is not None:
            current_row.deleted_at = None
            current_row.updated_by = actor_identity_id
    await session.flush()
    await _bump_membership_session(session, auth_store, membership)
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.roles.changed",
        entity_type="tenant_membership",
        entity_id=membership.id,
        tenant_id=tenant_id,
        before_jsonb={"role_codes": current},
        after_jsonb={"role_codes": requested},
        ip_address=ip_address,
    )
    await write_audit_log(
        session=session,
        tenant_id=tenant_id,
        actor_identity_id=actor_identity_id,
        action="platform.roles.changed",
        entity_type="tenant_membership",
        entity_id=membership.id,
        before_jsonb={"role_codes": current},
        after_jsonb={"role_codes": requested},
        ip_address=ip_address,
    )
    detail = await get_workspace_detail(session, tenant_id)
    match = next((p for p in detail.people if p.membership_id == membership.id), None)
    if match is None:
        raise NotFoundError("Person not found in workspace.")
    return match


async def export_workspace_for_console(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_identity_id: uuid.UUID,
    ip_address: str | None = None,
) -> tuple[bytes, str]:
    tenant = await _load_tenant(session, tenant_id)
    await activate_tenant_rls(session, tenant_id=tenant.id)
    ctx = TenantContext(
        identity_id=actor_identity_id,
        tenant_id=tenant.id,
        membership_id=actor_identity_id,
        auth_version=1,
    )
    zip_bytes, filename = await export_tenant_data_takeout_zip(
        session,
        ctx,
        skip_owner_check=True,
        record_export_job=False,
    )
    deletion = (
        await session.execute(
            select(PlatformWorkspaceDeletion).where(PlatformWorkspaceDeletion.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if deletion is None:
        session.add(
            PlatformWorkspaceDeletion(
                tenant_id=tenant.id,
                requested_by_identity_id=actor_identity_id,
                confirmation_slug=tenant.slug,
                export_completed_at=now,
                status="exported",
            )
        )
        await session.flush()
    else:
        deletion.export_completed_at = now
        if deletion.status == "cancelled":
            deletion.status = "exported"
            deletion.cancelled_at = None
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.exported",
        entity_type="tenant",
        entity_id=tenant.id,
        tenant_id=tenant.id,
        ip_address=ip_address,
    )
    return zip_bytes, filename


async def schedule_workspace_deletion(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    confirmation_slug: str,
    actor_identity_id: uuid.UUID,
    auth_store: AuthVersionStore,
    ip_address: str | None = None,
) -> PlatformDeletionResponse:
    tenant = await _load_tenant(session, tenant_id)
    if confirmation_slug.strip() != tenant.slug:
        raise ValidationError("Type the workspace slug to confirm deletion.")
    deletion = (
        await session.execute(
            select(PlatformWorkspaceDeletion).where(PlatformWorkspaceDeletion.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    if deletion is None or deletion.export_completed_at is None:
        raise ValidationError("Export the workspace data before scheduling deletion.")
    if deletion.status == "pending_retention":
        raise ConflictError("Deletion is already scheduled for this workspace.")
    now = datetime.now(UTC)
    deletion.status = "pending_retention"
    deletion.confirmation_slug = tenant.slug
    deletion.requested_by_identity_id = actor_identity_id
    deletion.retention_until = now + timedelta(days=WORKSPACE_DELETION_RETENTION_DAYS)
    deletion.cancelled_at = None
    deletion.completed_at = None
    await session.flush()
    if await active_workspace_lock(session, tenant.id) is None:
        await disable_workspace(
            session,
            tenant_id=tenant.id,
            actor_identity_id=actor_identity_id,
            reason="Workspace deletion retention",
            auth_store=auth_store,
            ip_address=ip_address,
        )
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.deletion_scheduled",
        entity_type="tenant",
        entity_id=tenant.id,
        tenant_id=tenant.id,
        after_jsonb={"retention_until": deletion.retention_until.isoformat()},
        ip_address=ip_address,
    )
    return PlatformDeletionResponse(
        tenant_id=tenant.id,
        status=deletion.status,
        retention_until=deletion.retention_until,
        export_completed_at=deletion.export_completed_at,
        message=(
            f"Deletion is scheduled. The workspace stays locked for "
            f"{WORKSPACE_DELETION_RETENTION_DAYS} days and can be cancelled during that time."
        ),
    )


async def cancel_workspace_deletion(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_identity_id: uuid.UUID,
    ip_address: str | None = None,
) -> PlatformDeletionResponse:
    tenant = await _load_tenant(session, tenant_id)
    deletion = (
        await session.execute(
            select(PlatformWorkspaceDeletion).where(PlatformWorkspaceDeletion.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    if deletion is None or deletion.status != "pending_retention":
        raise ConflictError("No deletion is scheduled for this workspace.")
    deletion.status = "cancelled"
    deletion.cancelled_at = datetime.now(UTC)
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.deletion_cancelled",
        entity_type="tenant",
        entity_id=tenant.id,
        tenant_id=tenant.id,
        ip_address=ip_address,
    )
    return PlatformDeletionResponse(
        tenant_id=tenant.id,
        status=deletion.status,
        retention_until=deletion.retention_until,
        export_completed_at=deletion.export_completed_at,
        message="Scheduled deletion was cancelled. Enable the workspace separately if it should reopen.",
    )


async def complete_workspace_deletion(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    confirmation_slug: str,
    actor_identity_id: uuid.UUID,
    ip_address: str | None = None,
) -> PlatformDeletionResponse:
    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()
    if tenant is None:
        raise NotFoundError("Workspace not found.")
    if confirmation_slug.strip() != tenant.slug:
        raise ValidationError("Type the workspace slug to confirm deletion.")
    deletion = (
        await session.execute(
            select(PlatformWorkspaceDeletion).where(PlatformWorkspaceDeletion.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    if deletion is None or deletion.status != "pending_retention" or deletion.retention_until is None:
        raise ValidationError("Schedule deletion and wait for the retention period to finish.")
    if deletion.retention_until > datetime.now(UTC):
        raise ValidationError("The retention period has not finished yet.")
    tenant.deleted_at = datetime.now(UTC)
    deletion.status = "completed"
    deletion.completed_at = tenant.deleted_at
    await write_platform_audit(
        session,
        actor_identity_id=actor_identity_id,
        action="platform.workspace.deleted",
        entity_type="tenant",
        entity_id=tenant.id,
        tenant_id=tenant.id,
        ip_address=ip_address,
    )
    return PlatformDeletionResponse(
        tenant_id=tenant.id,
        status=deletion.status,
        retention_until=deletion.retention_until,
        export_completed_at=deletion.export_completed_at,
        message="The workspace is retired. Records stay in KaryaHR and are not hard-deleted.",
    )
