"""Pydantic schemas for Pre-Joiners, Onboarding, Assets, Disciplinary, Rosters & Clearances."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field


class PreJoinerCreateRequest(BaseModel):
    legal_entity_id: uuid.UUID
    branch_id: uuid.UUID
    dept_id: uuid.UUID
    designation_id: uuid.UUID
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=200)
    expected_doj: date


class PreJoinerResponse(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    expected_doj: date
    status: str
    submitted_data: dict[str, Any]
    converted_employee_id: uuid.UUID | None
    invite_token: str | None = None
    invite_url: str | None = None
    invite_email_status: str = "pending"
    invite_email_error: str | None = None
    invite_sent_at: datetime | None = None
    token_expires_at: datetime


class PublicPreJoinerPortalResponse(BaseModel):
    id: uuid.UUID
    full_name: str
    email: str
    expected_doj: date
    status: str
    token_expires_at: datetime


class PublicPreJoinerKycResponse(BaseModel):
    id: uuid.UUID
    full_name: str
    status: str


class PreJoinerKycSubmitRequest(BaseModel):
    submitted_data: dict[str, Any]
    dpdp_consent: bool = False


class PublicPreJoinerPortalRequest(BaseModel):
    tenant_id: uuid.UUID
    invite_token: str = Field(..., min_length=16, max_length=256)


class PublicPreJoinerKycSubmitRequest(BaseModel):
    tenant_id: uuid.UUID
    invite_token: str = Field(..., min_length=16, max_length=256)
    submitted_data: dict[str, Any]
    dpdp_consent: bool = False


class OnboardingTaskResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    title: str
    category: str
    due_date: date | None
    completed_at: datetime | None
    can_complete: bool = False


class AssetTypeCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    code: str | None = Field(default=None, min_length=2, max_length=64)


class AssetTypeResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class AssetCreateRequest(BaseModel):
    employee_id: uuid.UUID
    asset_type: str = Field(..., min_length=2, max_length=64)
    serial_no: str = Field(..., min_length=2, max_length=120)
    issued_date: date
    returned_date: date | None = None


class AssetReturnRequest(BaseModel):
    returned_date: date
    return_condition: Literal["good", "damaged", "lost"] = "good"


class AssetResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    emp_code: str
    emp_name: str
    asset_type: str
    serial_no: str
    issued_date: date
    returned_date: date | None
    return_condition: str | None
    status: str
    created_by_name: str | None = None


class DisciplinaryCreateRequest(BaseModel):
    employee_id: uuid.UUID
    record_type: Literal["warning", "show_cause", "posh", "compliance"]
    incident_date: date
    summary: str = Field(..., min_length=5, max_length=2000)
    attachment_s3_key: str | None = None


class DisciplinaryResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    emp_code: str
    emp_name: str
    record_type: str
    incident_date: date
    summary: str
    status: str
    created_at: datetime


class ShiftRosterEntryInput(BaseModel):
    employee_id: uuid.UUID
    shift_id: uuid.UUID
    roster_date: date
    is_weekly_off: bool = False


class ShiftRosterBulkRequest(BaseModel):
    entries: list[ShiftRosterEntryInput] = Field(..., min_length=1, max_length=500)


class ShiftRosterResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    shift_id: uuid.UUID
    roster_date: date
    is_weekly_off: bool


class ExitClearanceActionRequest(BaseModel):
    status: Literal["cleared", "hold"]
    recovery_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    remarks: str | None = Field(default=None, max_length=500)


class ExitClearanceResponse(BaseModel):
    id: uuid.UUID
    exit_request_id: uuid.UUID
    department: str
    status: str
    recovery_amount: Decimal
    remarks: str | None
    acted_at: datetime | None


class LetterTemplateCreateRequest(BaseModel):
    legal_entity_id: uuid.UUID
    template_code: Literal["appointment", "confirmation", "increment", "relieving", "experience"]
    name: str = Field(..., min_length=2, max_length=150)
    body_template: str = Field(..., min_length=10)


class LetterTemplateResponse(BaseModel):
    id: uuid.UUID
    legal_entity_id: uuid.UUID
    template_code: str
    name: str
    body_template: str
    is_active: bool
