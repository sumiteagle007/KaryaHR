"""Platform Console request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class PlatformSessionResponse(BaseModel):
    identity_id: uuid.UUID
    email: str
    full_name: str
    mfa_enabled: bool
    is_platform_admin: bool = True
    session_scope: str = "platform"
    server_time_utc: datetime


class PlatformOwnerSummary(BaseModel):
    membership_id: uuid.UUID
    identity_id: uuid.UUID
    full_name: str
    email: str
    access_locked: bool


class PlatformWorkspaceSummary(BaseModel):
    tenant_id: uuid.UUID
    name: str
    slug: str
    status: str
    access_locked: bool
    deletion_status: str | None = None
    plan_code: str | None = None
    plan_name: str | None = None
    billed_seats: int = 0
    subscription_amount_inr: Decimal = Decimal("0.00")
    employee_active: int = 0
    employee_inactive: int = 0
    employee_all: int = 0
    login_accounts: int = 0
    owners: list[PlatformOwnerSummary] = []
    last_activity_at: datetime | None = None
    only_owner_locked: bool = False


class PlatformOverviewResponse(BaseModel):
    workspaces_total: int
    workspaces_trial: int
    workspaces_active: int
    workspaces_disabled: int
    workspaces_deleted: int
    employees_active: int
    employees_inactive: int
    employees_all: int
    login_accounts: int
    subscription_amount_inr: Decimal
    workspaces: list[PlatformWorkspaceSummary]


class PlatformPersonSummary(BaseModel):
    employee_id: uuid.UUID | None = None
    membership_id: uuid.UUID | None = None
    identity_id: uuid.UUID | None = None
    full_name: str
    email: str
    employee_status: str | None = None
    role_codes: list[str] = []
    is_owner: bool = False
    has_login: bool = False
    access_locked: bool = False
    lock_scope: str | None = None
    lock_reason: str | None = None
    no_login_message: str | None = None


class PlatformWorkspaceDetail(PlatformWorkspaceSummary):
    people: list[PlatformPersonSummary] = []
    roles: list[dict[str, str]] = []
    retention_until: datetime | None = None
    export_completed_at: datetime | None = None


class PlatformActivityItem(BaseModel):
    id: uuid.UUID
    source: str
    tenant_id: uuid.UUID | None = None
    tenant_name: str | None = None
    actor_identity_id: uuid.UUID | None = None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    created_at: datetime


class PlatformLockRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class PlatformPasswordResetResponse(BaseModel):
    status: str
    message: str


class PlatformRoleChangeRequest(BaseModel):
    role_codes: list[str] = Field(min_length=1)


class PlatformDeleteRequest(BaseModel):
    confirmation_slug: str = Field(min_length=2, max_length=100)


class PlatformDeletionResponse(BaseModel):
    tenant_id: uuid.UUID
    status: str
    retention_until: datetime | None = None
    export_completed_at: datetime | None = None
    message: str
