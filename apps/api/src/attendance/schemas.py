"""Pydantic v2 schemas for Attendance, Shifts, Policies, Geofence, Biometrics & Cutoff."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


class ShiftCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    start_time: time
    end_time: time
    is_night_shift: bool | None = None
    grace_mins: int = Field(default=15, ge=0, le=120)
    min_full_day_mins: int = Field(default=480, ge=60, le=960)
    min_half_day_mins: int = Field(default=240, ge=30, le=600)
    ot_eligible: bool = False
    ot_threshold_mins: int = Field(default=30, ge=0, le=240)
    ot_multiplier: Decimal = Field(default=Decimal("1.50"), ge=Decimal("1.00"), le=Decimal("3.00"))
    early_in_mins: int = Field(default=120, ge=0, le=360)
    late_out_mins: int = Field(default=240, ge=0, le=480)
    punch_debounce_mins: int = Field(default=2, ge=0, le=15)
    standard_break_mins: int = Field(default=60, ge=0, le=180)


class ShiftResponse(BaseModel):
    id: uuid.UUID
    name: str
    start_time: time
    end_time: time
    is_night_shift: bool
    crosses_midnight: bool = False
    grace_mins: int
    min_full_day_mins: int
    min_half_day_mins: int
    ot_eligible: bool
    ot_threshold_mins: int
    ot_multiplier: Decimal
    early_in_mins: int = 120
    late_out_mins: int = 240
    punch_debounce_mins: int = 2
    standard_break_mins: int = 60


class AttendancePolicyCreateRequest(BaseModel):
    scope_level: Literal["company", "branch", "dept", "employee"]
    scope_ref_id: uuid.UUID | None = None
    shift_id: uuid.UUID | None = None
    punch_pairing_mode: Literal["first_last", "paired_hours"] = "first_last"
    weekly_off_jsonb: dict[str, Any] = Field(default_factory=lambda: {"days": ["SUN"]})
    late_penalty_jsonb: dict[str, Any] = Field(default_factory=dict)
    ot_rules_jsonb: dict[str, Any] = Field(default_factory=dict)
    max_monthly_regularizations: int = Field(default=3, ge=0, le=31)
    web_strict_punch_window: bool = False


class AttendancePolicyResponse(BaseModel):
    id: uuid.UUID
    scope_level: str
    scope_ref_id: uuid.UUID | None
    shift_id: uuid.UUID | None
    punch_pairing_mode: str
    weekly_off_jsonb: dict[str, Any]
    max_monthly_regularizations: int
    web_strict_punch_window: bool = False


class HolidayCreateRequest(BaseModel):
    branch_id: uuid.UUID | None = None
    holiday_date: date
    name: str = Field(min_length=2, max_length=150)
    is_optional: bool = False


class HolidayResponse(BaseModel):
    id: uuid.UUID
    branch_id: uuid.UUID | None
    branch_name: str | None = None
    year: int
    holiday_date: date
    name: str
    is_optional: bool


class HolidayImportRowError(BaseModel):
    row_number: int
    field: str
    message: str


class HolidayImportValidRow(BaseModel):
    holiday_date: date
    name: str
    branch_id: uuid.UUID | None = None
    branch_name: str | None = None
    is_optional: bool = False


class HolidayImportPreviewResponse(BaseModel):
    total_rows: int
    valid_count: int
    error_count: int
    errors: list[HolidayImportRowError]
    valid_rows: list[HolidayImportValidRow]


class HolidayImportCommitRequest(BaseModel):
    rows: list[HolidayImportValidRow] = Field(min_length=1, max_length=500)


class HolidayImportCommitResponse(BaseModel):
    imported_count: int


class SelfieUploadUrlResponse(BaseModel):
    s3_key: str
    upload_url: str
    expires_in_seconds: int = 300


class PunchRequest(BaseModel):
    punch_type: Literal["in", "out"]
    source: Literal["web", "pwa"] = "pwa"
    client_punch_utc: datetime | None = None
    is_offline_synced: bool = False
    lat: Decimal | None = None
    lng: Decimal | None = None
    selfie_s3_key: str | None = None
    is_wfh: bool = False


class PunchResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    punch_time_utc: datetime
    clock_drift_mins: int
    verification_status: str
    work_date: date
    daily_status: str
    worked_mins: int


class BiometricPushItem(BaseModel):
    emp_code: str
    punch_time_utc: datetime
    punch_type: Literal["in", "out"]


class BiometricPushRequest(BaseModel):
    device_id: str
    punches: list[BiometricPushItem] = Field(min_length=1, max_length=500)


class BiometricPushResponse(BaseModel):
    accepted_count: int
    deduplicated_count: int


class DailyAttendanceItem(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    employee_name: str
    emp_code: str
    work_date: date
    shift_name: str | None = None
    is_night_shift: bool = False
    first_in_utc: datetime | None = None
    last_out_utc: datetime | None = None
    source: str | None = None
    status: str
    worked_mins: int
    late_mins: int
    ot_mins: int
    is_locked: bool


class TeamAttendanceMember(BaseModel):
    employee_id: uuid.UUID
    employee_name: str
    emp_code: str


class TodayAttendanceResponse(BaseModel):
    work_date: date
    status: str
    shift_name: str | None
    first_in_utc: datetime | None
    last_out_utc: datetime | None
    last_punch_type: Literal["in", "out"] | None
    next_punch_type: Literal["in", "out"]
    worked_mins: int
    crosses_midnight: bool = False
    is_night_shift: bool = False


class RegularizationCreateRequest(BaseModel):
    work_date: date
    requested_in: datetime
    requested_out: datetime
    reason: str = Field(min_length=3, max_length=500)


class OnDutyCreateRequest(BaseModel):
    work_date: date
    start_at: datetime
    end_at: datetime
    reason: str = Field(min_length=3, max_length=500)


class OnDutyResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    work_date: date
    start_at: datetime
    end_at: datetime
    approval_status: str
    reason: str


class RegularizationResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    work_date: date
    approval_status: str
    reason: str


class CutoffLockRequest(BaseModel):
    start_date: date
    end_date: date


class CutoffLockResponse(BaseModel):
    locked_records: int
    start_date: date
    end_date: date


class BreakSessionResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    work_date: date
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int
    is_active: bool
    close_reason: str | None = None


class BreakTodaySummary(BaseModel):
    work_date: date
    timezone: str
    break_count: int
    total_seconds: int
    active_break: BreakSessionResponse | None
    sessions: list[BreakSessionResponse]


class BreakHistoryResponse(BaseModel):
    start_date: date
    end_date: date
    sessions: list[BreakSessionResponse]
    breaks_by_date: dict[str, int]


class BreakReportRow(BaseModel):
    employee_id: uuid.UUID
    employee_name: str
    emp_code: str
    reporting_manager: str | None
    work_date: date
    break_count: int
    durations_seconds: list[int]
    total_seconds: int


class TeamAttendanceTodayMember(BaseModel):
    employee_id: uuid.UUID
    employee_name: str
    emp_code: str
    status: str


class TeamAttendanceTodayResponse(BaseModel):
    work_date: date
    present_count: int
    total_direct_reports: int
    members: list[TeamAttendanceTodayMember]


class ShiftAssignmentRequest(BaseModel):
    employee_id: uuid.UUID
    shift_id: uuid.UUID
    effective_from: date
    effective_to: date | None = None


class ShiftAssignmentResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    shift_id: uuid.UUID
    shift_name: str | None = None
    effective_from: date
    effective_to: date | None
