"""Platform schemas: Self-serve tenant signup, plans, and Support Access grants."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class TenantSignupRequest(BaseModel):
    company_name: str = Field(min_length=2, max_length=200)
    company_slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")
    owner_name: str = Field(min_length=2, max_length=200)
    owner_email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    plan_code: Literal["starter", "growth", "scale"] = "growth"
    gstin: str | None = Field(default=None, max_length=32)


class TenantSignupResponse(BaseModel):
    tenant_id: uuid.UUID
    tenant_slug: str
    legal_entity_id: uuid.UUID
    membership_id: uuid.UUID
    plan_code: str
    access_token: str
    expires_in_seconds: int = 900


class PlanSummary(BaseModel):
    code: str
    name: str
    base_fee_inr: Decimal
    included_seats: int
    pepm_inr: Decimal


class SupportAccessGrantCreateRequest(BaseModel):
    access_level: Literal["read_only", "edit"] = "read_only"
    duration_hours: Literal[4, 24] = 4
    reason: str = Field(min_length=5, max_length=500)
    mfa_code: str | None = Field(default=None, min_length=6, max_length=8)


class SupportAccessGrantResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    access_level: str
    reason: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime


class SupportAccessAssumeResponse(BaseModel):
    grant_id: uuid.UUID
    tenant_id: uuid.UUID
    access_level: str
    expires_at: datetime
    access_token: str
    expires_in_seconds: int
