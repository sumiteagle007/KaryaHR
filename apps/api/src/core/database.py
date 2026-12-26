"""Database engines, fail-closed transaction-scoped RLS, and Support Access read-only guard."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.core.config import settings
from src.core.exceptions import ForbiddenError


@dataclass(frozen=True)
class TenantContext:
    """Authenticated tenant & identity context derived exclusively from signed JWT."""

    identity_id: uuid.UUID
    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    auth_version: int
    support_grant_id: uuid.UUID | None = None
    active_role: str | None = None


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        # statement_cache_size=0 required when connecting through PgBouncer transaction mode
        _engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            connect_args={"statement_cache_size": 0},
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


async def activate_auth_bootstrap(session: AsyncSession) -> None:
    """Allow identity/platform lookups during login, signup, and seed under FORCE RLS."""
    dialect = getattr(getattr(session, "bind", None), "dialect", None)
    if dialect is None or dialect.name == "postgresql":
        await session.execute(text("SELECT set_config('app.auth_bootstrap', '1', true)"))


async def get_platform_db() -> AsyncIterator[AsyncSession]:
    """Provide an explicit transaction session for platform/identity tables.

    Callers must inject this with ``Depends(get_platform_db, scope="function")``.
    FastAPI closes request-scoped sessions only after the response is sent, so a
    client that immediately reads its own write can otherwise observe the old row.

    This session stays fail-closed under FORCE RLS. Callers that need identity or
    platform-table lookups must activate the matching RLS context themselves.
    """
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            yield session


async def get_platform_console_db() -> AsyncIterator[AsyncSession]:
    """Platform Console handler session with auth bootstrap for FORCE RLS tables.

    Console routes authorize the Platform Owner on a separate session, then open
    this handler session. Without ``app.auth_bootstrap``, FORCE RLS hides
    ``identities`` and the other platform tables, and session lookup fails.
    """
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            await activate_auth_bootstrap(session)
            yield session


async def activate_identity_rls(
    session: AsyncSession,
    *,
    identity_id: uuid.UUID,
) -> None:
    """Bind transaction-local identity_id so FORCE RLS permits self-membership workspace lookup."""
    dialect = getattr(getattr(session, "bind", None), "dialect", None)
    if dialect is None or dialect.name == "postgresql":
        await session.execute(
            text("SELECT set_config('app.current_identity_id', :iid, true)"),
            {"iid": str(identity_id)},
        )


async def activate_tenant_rls(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    support_grant_id: uuid.UUID | None = None,
) -> None:
    """Bind transaction-local tenant_id for FORCE RLS and enforce Support Access DB guard."""
    # PgBouncer-safe LOCAL set_config (never session-scoped SET)
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )

    if support_grant_id is not None:
        from src.platform.models import SupportAccessGrant

        stmt = select(SupportAccessGrant).where(
            SupportAccessGrant.id == support_grant_id,
            SupportAccessGrant.tenant_id == tenant_id,
        )
        grant = (await session.execute(stmt)).scalar_one_or_none()
        now = datetime.now(UTC)
        if grant is None or grant.revoked_at is not None or grant.expires_at <= now:
            raise ForbiddenError(
                "Support access grant is expired, revoked, or invalid for this tenant.",
                code="SUPPORT_ACCESS_INVALID",
            )
        if grant.access_level == "read_only":
            # BUG-002: Enforce DB-level read-only transaction so no mutation can execute
            await session.execute(text("SET TRANSACTION READ ONLY"))
