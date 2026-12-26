"""Pydantic request and response schemas for authentication, MFA, and RBAC."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    tenant_slug: str | None = None
    role_code: str | None = Field(default=None, max_length=64)


class AccountChoice(BaseModel):
    role_code: str
    label: str


class WorkspaceSummary(BaseModel):
    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    membership_id: uuid.UUID
    role_codes: list[str]
    requires_mfa: bool


class AuthTokenResponse(BaseModel):
    status: str  # authenticated | mfa_required | mfa_enrollment_required | password_change_required
    access_token: str | None = None
    token_type: str = "bearer"  # noqa: S105
    expires_in_seconds: int = 900
    mfa_challenge_token: str | None = None
    workspaces: list[WorkspaceSummary] = []
    accounts: list[AccountChoice] = []
    session_scope: str = "workspace"
    is_platform_admin: bool = False


class SwitchTenantRequest(BaseModel):
    tenant_id: uuid.UUID


class SwitchRoleRequest(BaseModel):
    role_code: str = Field(min_length=1, max_length=64)


class MfaVerifyRequest(BaseModel):
    mfa_challenge_token: str
    code: str = Field(min_length=6, max_length=8)


class MfaSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class MfaSetupRequest(BaseModel):
    current_code: str | None = Field(default=None, min_length=6, max_length=8)


class MfaConfirmSetupRequest(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ForgotPasswordResponse(BaseModel):
    status: str = "reset_dispatched"
    message: str
    expires_in_seconds: int = 900
    debug_reset_token: str | None = None


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    reset_token: str = Field(min_length=6, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ChangeTemporaryPasswordRequest(BaseModel):
    email: EmailStr
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class SetupChecklistItem(BaseModel):
    id: str
    title: str
    completed: bool
    phase: str


class AuthMeResponse(BaseModel):
    identity_id: uuid.UUID
    email: str
    full_name: str
    mfa_enabled: bool
    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    multi_entity_enabled: bool
    membership_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    role_codes: list[str]
    active_role: str | None = None
    accounts: list[AccountChoice] = []
    permissions: list[str]
    sensitive_flags: list[str]
    workspaces: list[WorkspaceSummary]
    setup_checklist: list[SetupChecklistItem]
    server_time_utc: datetime
    is_platform_admin: bool = False
