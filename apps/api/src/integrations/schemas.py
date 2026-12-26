"""Pydantic v2 schemas for Enterprise Finance Sync, APIs/Webhooks, Custom Reports, Messaging & SSO."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field

PayoutProviderLiteral = Literal["razorpayx", "cashfree"]
JvFormatLiteral = Literal["json", "tally_xml", "zoho_csv"]
ScheduleCadenceLiteral = Literal["daily_0800", "weekly_monday_0800", "monthly_1st_0800"]
MessagingChannelLiteral = Literal["sms", "whatsapp"]
SsoProviderLiteral = Literal["oidc_google", "oidc_entra", "oidc_custom", "saml2"]


# ---------------------------------------------------------------------------
# 1. Accounting Ledger Mapping, Tally/Zoho JV & Direct Bank-API Payouts
# ---------------------------------------------------------------------------
class LedgerMappingUpsertRequest(BaseModel):
    legal_entity_id: uuid.UUID | None = None
    component_code: str = Field(..., min_length=2, max_length=48)
    ledger_name: str = Field(..., min_length=2, max_length=160)
    account_code: str | None = Field(default=None, max_length=48)
    entry_side: Literal["debit", "credit"]


class LedgerMappingResponse(BaseModel):
    id: uuid.UUID
    legal_entity_id: uuid.UUID
    component_code: str
    ledger_name: str
    account_code: str | None
    entry_side: str


class JournalVoucherLine(BaseModel):
    component_code: str
    ledger_name: str
    account_code: str | None = None
    entry_side: Literal["debit", "credit"]
    amount: Decimal


class PayrollJournalVoucherResponse(BaseModel):
    payroll_run_id: uuid.UUID
    voucher_number: str
    voucher_date: date
    narration: str
    total_debits: Decimal
    total_credits: Decimal
    is_balanced: bool
    lines: list[JournalVoucherLine]


class DirectPayoutBatchRequest(BaseModel):
    provider: PayoutProviderLiteral = "razorpayx"
    source_account_identifier: str = Field(..., min_length=4, max_length=120)


class DirectPayoutBatchResponse(BaseModel):
    disbursement_batch_id: uuid.UUID
    payroll_run_id: uuid.UUID
    provider: str
    total_items: int
    excluded_on_hold_count: int
    total_amount_inr: Decimal
    batch_payload: dict[str, Any]


# ---------------------------------------------------------------------------
# 2. Public Scoped REST API Keys & Outbound HMAC Webhooks
# ---------------------------------------------------------------------------
class PublicApiKeyCreateRequest(BaseModel):
    name: str = Field(..., min_length=3, max_length=120)
    scopes: list[str] = Field(..., min_length=1, max_length=12)
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


class PublicApiKeyResponse(BaseModel):
    id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    raw_api_key: str | None = None
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class WebhookEndpointCreateRequest(BaseModel):
    description: str = Field(..., min_length=3, max_length=200)
    target_url: str = Field(..., min_length=10, max_length=1000)
    subscribed_events: list[str] = Field(..., min_length=1, max_length=20)


class WebhookEndpointResponse(BaseModel):
    id: uuid.UUID
    description: str
    target_url: str
    subscribed_events: list[str]
    signing_secret_once: str | None = None
    is_active: bool
    failure_count: int
    created_at: datetime


class WebhookTestDispatchResponse(BaseModel):
    delivery_id: uuid.UUID
    endpoint_id: uuid.UUID
    event_type: str
    signature_header: str
    status: str
    created_at: datetime


# ---------------------------------------------------------------------------
# 3. Custom Report Builder & Scheduled Email Reports
# ---------------------------------------------------------------------------
class CustomReportCreateRequest(BaseModel):
    name: str = Field(..., min_length=3, max_length=160)
    base_report_code: str = Field(..., min_length=3, max_length=48)
    selected_columns: list[str] = Field(..., min_length=1, max_length=30)
    filters: dict[str, Any] = Field(default_factory=dict)
    schedule_cadence: ScheduleCadenceLiteral | None = None
    recipient_emails: list[EmailStr] = Field(default_factory=list)


class CustomReportDefinitionResponse(BaseModel):
    id: uuid.UUID
    name: str
    base_report_code: str
    selected_columns: list[str]
    filters: dict[str, Any]
    schedule_cadence: str | None
    recipient_emails: list[str]
    last_sent_at: datetime | None
    created_at: datetime


class CustomReportExecutionResponse(BaseModel):
    definition_id: uuid.UUID
    name: str
    base_report_code: str
    columns: list[str]
    rows: list[dict[str, Any]]
    total_rows: int
    generated_at: datetime


# ---------------------------------------------------------------------------
# 4. SMS / WhatsApp Business Alerts & Enterprise SSO (OIDC / SAML 2.0)
# ---------------------------------------------------------------------------
class MessagingConfigUpsertRequest(BaseModel):
    channel: MessagingChannelLiteral
    provider: str = Field(..., min_length=2, max_length=48)
    sender_id_or_phone: str = Field(..., min_length=3, max_length=64)
    dlt_entity_id: str | None = Field(default=None, max_length=64)
    api_key: str = Field(..., min_length=8, max_length=500)
    is_active: bool = True


class MessagingConfigResponse(BaseModel):
    id: uuid.UUID
    channel: str
    provider: str
    sender_id_or_phone: str
    dlt_entity_id: str | None
    is_active: bool
    updated_at: datetime


class MessagingDispatchRequest(BaseModel):
    channel: MessagingChannelLiteral
    recipient_membership_id: uuid.UUID
    recipient_phone: str = Field(..., min_length=10, max_length=20)
    template_title: str = Field(..., min_length=3, max_length=120)
    message_body: str = Field(..., min_length=5, max_length=1000)


class SsoProviderUpsertRequest(BaseModel):
    provider_type: SsoProviderLiteral
    display_name: str = Field(..., min_length=3, max_length=120)
    issuer_url: str = Field(..., min_length=10, max_length=500)
    authorization_endpoint: str = Field(..., min_length=10, max_length=500)
    client_id: str = Field(..., min_length=3, max_length=200)
    client_secret: str = Field(..., min_length=8, max_length=500)
    allowed_domains: list[str] = Field(..., min_length=1, max_length=20)
    enforce_sso_only: bool = False
    is_active: bool = True


class SsoProviderResponse(BaseModel):
    id: uuid.UUID
    provider_type: str
    display_name: str
    issuer_url: str
    authorization_endpoint: str
    client_id: str
    allowed_domains: list[str]
    enforce_sso_only: bool
    is_active: bool
    updated_at: datetime


class SsoDiscoverRequest(BaseModel):
    tenant_slug: str = Field(..., min_length=2, max_length=80)
    email: EmailStr
    redirect_uri: str | None = Field(default=None, max_length=500)


class SsoDiscoverResponse(BaseModel):
    provider_type: str
    display_name: str
    enforce_sso_only: bool
    authorization_url: str
    state: str
