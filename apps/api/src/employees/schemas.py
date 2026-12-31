"""Pydantic v2 schemas for Employee Master, History, Sensitive Data, and Bulk Excel Import."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field


class SensitiveInput(BaseModel):
    pan: str | None = Field(default=None, max_length=20)
    aadhaar: str | None = Field(default=None, max_length=20)
    uan: str | None = Field(default=None, max_length=32)
    esic_no: str | None = Field(default=None, max_length=32)
    bank_account: str | None = Field(default=None, max_length=40)
    bank_ifsc: str | None = Field(default=None, max_length=16)
    bank_name: str | None = Field(default=None, max_length=150)


class ContactNomineeInput(BaseModel):
    id: uuid.UUID | None = None
    record_type: Literal["emergency", "dependent", "nominee"]
    name: str = Field(min_length=1, max_length=150)
    relation: str = Field(min_length=1, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    nomination_pct: Decimal | None = Field(default=None, ge=0, le=100)


class EmployeeCreateRequest(BaseModel):
    legal_entity_id: uuid.UUID | None = None
    branch_id: uuid.UUID
    dept_id: uuid.UUID
    designation_id: uuid.UUID
    grade_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    dotted_manager_id: uuid.UUID | None = None
    cost_center_id: uuid.UUID | None = None
    pay_group_id: uuid.UUID | None = None

    emp_code: str | None = Field(default=None, min_length=2, max_length=64)
    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = Field(min_length=1, max_length=120)
    work_email: EmailStr
    phone: str | None = Field(default=None, max_length=32)
    dob: date | None = None
    gender: str | None = Field(default=None, max_length=32)
    employment_type: Literal["full_time", "part_time", "contract", "intern", "consultant"] = "full_time"
    employee_category: str | None = Field(default=None, max_length=64)
    status: Literal["probation", "active", "notice", "exited"] = "probation"
    doj: date
    probation_end_date: date | None = None
    contract_end_date: date | None = None
    custom_fields: dict[str, Any] = Field(default_factory=dict)

    annual_ctc: Decimal = Field(default=Decimal("0.00"), ge=0)
    sensitive: SensitiveInput | None = None
    provision_login: bool = False
    initial_password: str | None = Field(default=None, min_length=12, max_length=128)
    role_codes: list[str] = Field(default_factory=lambda: ["employee"])
    shift_id: uuid.UUID | None = None


class EmployeeAccessProvisionRequest(BaseModel):
    password: str | None = Field(default=None, min_length=12, max_length=128)
    role_codes: list[str] = Field(default_factory=lambda: ["employee"], min_length=1)
    data_scope: Literal["TENANT_ALL", "SCOPED", "DEPT", "SUB_TREE", "DIRECT", "SELF"] | None = None


class EmployeeAccessProvisionResponse(BaseModel):
    employee_id: uuid.UUID
    membership_id: uuid.UUID
    email: str
    role_codes: list[str]
    login_provisioned: bool


class EmployeeUpdateRequest(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=120)
    last_name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    emp_code: str | None = Field(default=None, min_length=2, max_length=64)
    manager_id: uuid.UUID | None = None
    dotted_manager_id: uuid.UUID | None = None
    employee_category: str | None = Field(default=None, max_length=64)
    contract_end_date: date | None = None
    custom_fields: dict[str, Any] | None = None
    shift_id: uuid.UUID | None = None
    shift_effective_from: date | None = None
    work_email: EmailStr | None = None
    dob: date | None = None
    gender: str | None = Field(default=None, max_length=32)
    employment_type: Literal["full_time", "part_time", "contract", "intern", "consultant"] | None = None
    status: Literal["probation", "active", "notice", "exited"] | None = None
    doj: date | None = None
    probation_end_date: date | None = None
    legal_entity_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    dept_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    grade_id: uuid.UUID | None = None
    cost_center_id: uuid.UUID | None = None
    pay_group_id: uuid.UUID | None = None
    sensitive: SensitiveInput | None = None
    contacts: list[ContactNomineeInput] | None = None
    job_effective_from: date | None = None
    job_change_reason: Literal["promotion", "transfer", "restructure", "pay_group_change"] | None = None


class JobChangeRequest(BaseModel):
    effective_from: date
    branch_id: uuid.UUID
    dept_id: uuid.UUID
    designation_id: uuid.UUID
    grade_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    pay_group_id: uuid.UUID | None = None
    change_reason: Literal["promotion", "transfer", "restructure", "pay_group_change"]


class CompensationRevisionRequest(BaseModel):
    effective_from: date
    annual_ctc: Decimal = Field(gt=0)
    monthly_gross: Decimal | None = Field(default=None, ge=0)
    components: dict[str, Decimal] = Field(default_factory=dict)
    revision_reason: str = Field(min_length=2, max_length=128)


class ProbationActionRequest(BaseModel):
    action: Literal["confirm", "extend"]
    new_probation_end_date: date | None = None


class SensitiveOutput(BaseModel):
    pan: str | None = None
    aadhaar_last4: str | None = None
    uan: str | None = None
    esic_no: str | None = None
    bank_account_masked: str | None = None
    bank_ifsc: str | None = None
    bank_name: str | None = None


class JobHistoryItem(BaseModel):
    id: uuid.UUID
    effective_from: date
    effective_to: date | None
    branch_id: uuid.UUID
    dept_id: uuid.UUID
    designation_id: uuid.UUID
    grade_id: uuid.UUID | None
    manager_id: uuid.UUID | None
    pay_group_id: uuid.UUID | None
    change_reason: str


class CompHistoryItem(BaseModel):
    id: uuid.UUID
    effective_from: date
    effective_to: date | None
    annual_ctc: Decimal
    monthly_gross: Decimal
    components: dict[str, Any]
    revision_reason: str
    arrears_processed: bool


class DocumentItem(BaseModel):
    id: uuid.UUID
    doc_type: str
    sensitivity_class: str
    file_name: str
    scan_status: str
    verification_status: str
    expiry_date: date | None


class ContactNomineeItem(BaseModel):
    id: uuid.UUID
    record_type: str
    name: str
    relation: str
    phone: str | None
    nomination_pct: Decimal | None


class EmployeeListItem(BaseModel):
    id: uuid.UUID
    emp_code: str
    first_name: str
    last_name: str
    work_email: str
    branch_id: uuid.UUID
    dept_id: uuid.UUID
    designation_id: uuid.UUID
    manager_id: uuid.UUID | None
    employment_type: str
    status: str
    doj: date


class EmployeeListResponse(BaseModel):
    items: list[EmployeeListItem]
    total: int
    page: int
    page_size: int


class EmployeeDetailResponse(BaseModel):
    id: uuid.UUID
    legal_entity_id: uuid.UUID
    emp_code: str
    first_name: str
    last_name: str
    work_email: str
    phone: str | None
    dob: date | None
    gender: str | None
    branch_id: uuid.UUID
    dept_id: uuid.UUID
    designation_id: uuid.UUID
    grade_id: uuid.UUID | None
    manager_id: uuid.UUID | None
    manager_name: str | None = None
    manager_status: str | None = None
    manager_needs_reassignment: bool = False
    shift_id: uuid.UUID | None = None
    shift_name: str | None = None
    dotted_manager_id: uuid.UUID | None
    cost_center_id: uuid.UUID | None
    pay_group_id: uuid.UUID | None
    employment_type: str
    employee_category: str | None
    status: str
    doj: date
    probation_end_date: date | None
    contract_end_date: date | None
    custom_fields: dict[str, Any]
    sensitive_data: SensitiveOutput | None = None
    contacts: list[ContactNomineeItem] = Field(default_factory=list)
    membership_id: uuid.UUID | None = None
    assigned_roles: list[str] = Field(default_factory=list)
    job_history: list[JobHistoryItem] = []
    compensation_history: list[CompHistoryItem] | None = None
    documents: list[DocumentItem] = []


class EmployeePickerItem(BaseModel):
    id: uuid.UUID
    emp_code: str
    first_name: str
    last_name: str
    status: str


class OrgChartNode(BaseModel):
    id: uuid.UUID
    emp_code: str
    name: str
    designation: str
    department: str
    role_label: str
    manager_id: uuid.UUID | None
    manager_inactive: bool = False
    children: list[OrgChartNode] = Field(default_factory=list)


OrgChartNode.model_rebuild()


class BulkImportRowError(BaseModel):
    row_number: int
    field: str
    message: str


class BulkImportValidRow(BaseModel):
    row_number: int
    emp_code: str | None
    first_name: str
    last_name: str
    work_email: str
    doj: date
    employment_type: str
    branch_name: str
    department_name: str
    designation_name: str
    annual_ctc: Decimal
    pan: str | None = None
    bank_account: str | None = None
    bank_ifsc: str | None = None


class BulkImportPreviewResponse(BaseModel):
    total_rows: int
    valid_count: int
    error_count: int
    errors: list[BulkImportRowError]
    valid_rows: list[BulkImportValidRow]


class BulkImportCommitRequest(BaseModel):
    rows: list[BulkImportValidRow] = Field(min_length=1, max_length=1000)


class BulkImportCommitResponse(BaseModel):
    imported_count: int
    emp_codes: list[str]
