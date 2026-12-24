"""Platform access-lock checks used by sign-in and tenant request handling."""

from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import ForbiddenError
from src.platform.models import PlatformAccessLock, Tenant

ACCESS_TEMPORARILY_DISABLED = "Access is temporarily disabled."
ACCESS_DISABLED_CODE = "ACCESS_TEMPORARILY_DISABLED"
WORKSPACE_RETIRED = "This workspace is no longer available."
WORKSPACE_RETIRED_CODE = "WORKSPACE_RETIRED"

LOCK_SCOPE_WORKSPACE = "workspace"
LOCK_SCOPE_OWNER = "owner"
LOCK_SCOPE_EMPLOYEE = "employee"
PERSON_LOCK_SCOPES = (LOCK_SCOPE_OWNER, LOCK_SCOPE_EMPLOYEE)


def raise_access_temporarily_disabled() -> None:
    raise ForbiddenError(ACCESS_TEMPORARILY_DISABLED, code=ACCESS_DISABLED_CODE)


async def workspace_is_retired(session: AsyncSession, tenant_id: uuid.UUID) -> bool:
    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()
    return tenant is None or tenant.deleted_at is not None


async def active_workspace_lock(
    session: AsyncSession, tenant_id: uuid.UUID
) -> PlatformAccessLock | None:
    return (
        await session.execute(
            select(PlatformAccessLock).where(
                PlatformAccessLock.tenant_id == tenant_id,
                PlatformAccessLock.lock_scope == LOCK_SCOPE_WORKSPACE,
                PlatformAccessLock.unlocked_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def active_person_lock(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> PlatformAccessLock | None:
    return (
        await session.execute(
            select(PlatformAccessLock).where(
                PlatformAccessLock.tenant_id == tenant_id,
                PlatformAccessLock.membership_id == membership_id,
                PlatformAccessLock.lock_scope.in_(PERSON_LOCK_SCOPES),
                PlatformAccessLock.unlocked_at.is_(None),
            )
        )
    ).scalars().first()


async def membership_access_blocked(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> bool:
    """True when a workspace lock or an independent person lock blocks this membership."""
    if await workspace_is_retired(session, tenant_id):
        return True
    if await active_workspace_lock(session, tenant_id) is not None:
        return True
    return await active_person_lock(session, tenant_id=tenant_id, membership_id=membership_id) is not None


async def assert_membership_access_allowed(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> None:
    if await workspace_is_retired(session, tenant_id):
        raise ForbiddenError(WORKSPACE_RETIRED, code=WORKSPACE_RETIRED_CODE)
    if await membership_access_blocked(session, tenant_id=tenant_id, membership_id=membership_id):
        raise_access_temporarily_disabled()


async def locked_membership_ids_for_tenant(
    session: AsyncSession, tenant_id: uuid.UUID
) -> set[uuid.UUID]:
    rows = (
        await session.execute(
            select(PlatformAccessLock.membership_id).where(
                PlatformAccessLock.tenant_id == tenant_id,
                PlatformAccessLock.lock_scope.in_(PERSON_LOCK_SCOPES),
                PlatformAccessLock.unlocked_at.is_(None),
                PlatformAccessLock.membership_id.is_not(None),
            )
        )
    ).scalars().all()
    return {mid for mid in rows if mid is not None}


async def tenant_has_any_active_lock(session: AsyncSession, tenant_id: uuid.UUID) -> bool:
    row = (
        await session.execute(
            select(PlatformAccessLock.id).where(
                PlatformAccessLock.tenant_id == tenant_id,
                PlatformAccessLock.unlocked_at.is_(None),
                or_(
                    PlatformAccessLock.lock_scope == LOCK_SCOPE_WORKSPACE,
                    PlatformAccessLock.lock_scope.in_(PERSON_LOCK_SCOPES),
                ),
            ).limit(1)
        )
    ).scalar_one_or_none()
    return row is not None
