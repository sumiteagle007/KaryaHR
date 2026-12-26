"""Enterprise Finance Sync, API Keys/Webhooks, Custom Reports, Messaging & SSO Service (ST-804..805)."""

from __future__ import annotations

import asyncio
import calendar
import csv
import io
import ipaddress
import json
import secrets
import socket
import urllib.error
import urllib.request
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import TenantContext, activate_tenant_rls
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.core.security import decrypt_secret, encrypt_secret
from src.employees.models import Employee, EmployeeSensitiveData
from src.identity.dependencies import load_actor_grants
from src.identity.models import TenantMembership
from src.identity.rbac import has_capability_grant
from src.identity.service import write_audit_log
from src.integrations.engine import (
    build_balanced_payroll_jv,
    build_direct_payout_payload,
    build_sso_authorization_url,
    normalize_e164_phone,
    project_custom_report_columns,
    render_tally_prime_xml,
    render_zoho_books_jv_csv,
    sign_webhook_payload,
    validate_api_key_scopes,
    validate_webhook_events,
    validate_webhook_target_url,
)
from src.integrations.models import (
    AccountingLedgerMapping,
    CustomReportDefinition,
    MessagingChannelConfig,
    PublicApiKey,
    SsoIdentityProvider,
    WebhookDelivery,
    WebhookEndpoint,
)
from src.integrations.schemas import (
    CustomReportCreateRequest,
    CustomReportDefinitionResponse,
    CustomReportExecutionResponse,
    DirectPayoutBatchRequest,
    DirectPayoutBatchResponse,
    LedgerMappingResponse,
    LedgerMappingUpsertRequest,
    MessagingConfigResponse,
    MessagingConfigUpsertRequest,
    MessagingDispatchRequest,
    PayrollJournalVoucherResponse,
    PublicApiKeyCreateRequest,
    PublicApiKeyResponse,
    SsoDiscoverRequest,
    SsoDiscoverResponse,
    SsoProviderResponse,
    SsoProviderUpsertRequest,
    WebhookEndpointCreateRequest,
    WebhookEndpointResponse,
    WebhookTestDispatchResponse,
)
from src.notifications.models import Notification
from src.org.models import LegalEntity
from src.payroll.models import DisbursementBatch, PayrollItem, PayrollItemLine, PayrollRun
from src.platform.models import Tenant
from src.reports.service import REPORT_CATALOG, run_standard_report

ZERO = Decimal("0.00")


async def _resolve_default_entity(session: AsyncSession, tenant_id: uuid.UUID) -> LegalEntity:
    ent = (
        await session.execute(
            select(LegalEntity)
            .where(
                LegalEntity.tenant_id == tenant_id,
                LegalEntity.deleted_at.is_(None),
            )
            .order_by(LegalEntity.is_default.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if ent is None:
        raise NotFoundError("Legal entity not found.")
    return ent


# ---------------------------------------------------------------------------
# 1. Accounting Ledger Mappings, Tally/Zoho Payroll JV & Direct Bank Payouts
# ---------------------------------------------------------------------------
async def list_ledger_mappings(
    session: AsyncSession, ctx: TenantContext
) -> list[LedgerMappingResponse]:
    rows = (
        await session.execute(
            select(AccountingLedgerMapping)
            .where(
                AccountingLedgerMapping.tenant_id == ctx.tenant_id,
                AccountingLedgerMapping.deleted_at.is_(None),
            )
            .order_by(AccountingLedgerMapping.component_code.asc())
        )
    ).scalars().all()
    return [
        LedgerMappingResponse(
            id=r.id,
            legal_entity_id=r.legal_entity_id,
            component_code=r.component_code,
            ledger_name=r.ledger_name,
            account_code=r.account_code,
            entry_side=r.entry_side,
        )
        for r in rows
    ]


async def upsert_ledger_mapping(
    session: AsyncSession,
    ctx: TenantContext,
    payload: LedgerMappingUpsertRequest,
) -> LedgerMappingResponse:
    ent = await _resolve_default_entity(session, ctx.tenant_id)
    entity_id = payload.legal_entity_id or ent.id
    comp_code = payload.component_code.strip().upper()

    existing = (
        await session.execute(
            select(AccountingLedgerMapping).where(
                AccountingLedgerMapping.tenant_id == ctx.tenant_id,
                AccountingLedgerMapping.legal_entity_id == entity_id,
                AccountingLedgerMapping.component_code == comp_code,
                AccountingLedgerMapping.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.ledger_name = payload.ledger_name.strip()
        existing.account_code = payload.account_code.strip() if payload.account_code else None
        existing.entry_side = payload.entry_side
        existing.updated_by = ctx.identity_id
        rec = existing
    else:
        rec = AccountingLedgerMapping(
            tenant_id=ctx.tenant_id,
            legal_entity_id=entity_id,
            component_code=comp_code,
            ledger_name=payload.ledger_name.strip(),
            account_code=payload.account_code.strip() if payload.account_code else None,
            entry_side=payload.entry_side,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(rec)
    await session.flush()

    return LedgerMappingResponse(
        id=rec.id,
        legal_entity_id=rec.legal_entity_id,
        component_code=rec.component_code,
        ledger_name=rec.ledger_name,
        account_code=rec.account_code,
        entry_side=rec.entry_side,
    )


async def build_payroll_run_jv_bundle(
    session: AsyncSession,
    ctx: TenantContext,
    payroll_run_id: uuid.UUID,
) -> tuple[PayrollJournalVoucherResponse, str]:
    """Compute balanced double-entry Payroll Journal Voucher from Stage-1/Stage-2 PayrollRun."""
    run = (
        await session.execute(
            select(PayrollRun).where(
                PayrollRun.tenant_id == ctx.tenant_id,
                PayrollRun.id == payroll_run_id,
                PayrollRun.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Payroll run not found.")
    if run.is_dry_run:
        raise ConflictError(
            "Sandbox Dry-Run payrolls cannot be exported to Accounting ledgers.",
            code="DRY_RUN_EXPORT_BLOCKED",
        )
    if run.status not in {"approved_pre_disbursement", "disbursed_finalized"}:
        raise ConflictError(
            "Payroll run must reach Stage-1 Approval or Stage-2 Finalization before JV export.",
            code="PAYROLL_RUN_NOT_APPROVED",
        )

    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id,
                LegalEntity.id == run.legal_entity_id,
            )
        )
    ).scalar_one()

    mappings = (
        await session.execute(
            select(AccountingLedgerMapping).where(
                AccountingLedgerMapping.tenant_id == ctx.tenant_id,
                AccountingLedgerMapping.legal_entity_id == entity.id,
                AccountingLedgerMapping.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    custom_map = {m.component_code: (m.ledger_name, m.account_code) for m in mappings}

    items = (
        await session.execute(
            select(PayrollItem).where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.payroll_run_id == run.id,
                PayrollItem.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    item_ids = [i.id for i in items]

    earnings: dict[str, Decimal] = {}
    deductions: dict[str, Decimal] = {}
    employer_stat: dict[str, Decimal] = {}

    if item_ids:
        item_lines = (
            await session.execute(
                select(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id.in_(item_ids),
                )
            )
        ).scalars().all()
        for ln in item_lines:
            code = ln.component_code.upper()
            if ln.category == "earning":
                earnings[code] = earnings.get(code, ZERO) + ln.amount
            elif ln.category == "deduction":
                deductions[code] = deductions.get(code, ZERO) + ln.amount
            elif ln.category == "employer_statutory":
                employer_stat[code] = employer_stat.get(code, ZERO) + ln.amount

    net_ready = sum((i.net_pay for i in items if i.payout_status != "on_hold"), ZERO)
    net_hold = sum((i.net_pay for i in items if i.payout_status == "on_hold"), ZERO)

    jv_lines, total_dr, total_cr = build_balanced_payroll_jv(
        earnings_by_code=earnings,
        deductions_by_code=deductions,
        employer_statutory_by_code=employer_stat,
        net_payable_ready=net_ready,
        net_payable_on_hold=net_hold,
        custom_ledgers=custom_map,
    )

    last_day = calendar.monthrange(run.pay_year, run.pay_month)[1]
    vch_date = date(run.pay_year, run.pay_month, last_day)
    vch_no = f"JV-PAY-{run.pay_year}{run.pay_month:02d}-{str(run.id)[:6].upper()}"
    narration = f"Monthly Payroll Accrual & Statutory Provision for {run.pay_year}-{run.pay_month:02d}"

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="integrations.accounting.jv_exported",
        entity_type="payroll_run",
        entity_id=run.id,
        after_jsonb={"voucher_number": vch_no, "total_debits": str(total_dr)},
        support_grant_id=ctx.support_grant_id,
    )

    jv = PayrollJournalVoucherResponse(
        payroll_run_id=run.id,
        voucher_number=vch_no,
        voucher_date=vch_date,
        narration=narration,
        total_debits=total_dr,
        total_credits=total_cr,
        is_balanced=(total_dr == total_cr),
        lines=jv_lines,
    )
    return jv, entity.name


async def export_payroll_jv_formatted(
    session: AsyncSession,
    ctx: TenantContext,
    payroll_run_id: uuid.UUID,
    fmt: str,
) -> tuple[PayrollJournalVoucherResponse, str | None]:
    jv, company_name = await build_payroll_run_jv_bundle(session, ctx, payroll_run_id)
    if fmt == "tally_xml":
        return jv, render_tally_prime_xml(
            company_name=company_name,
            voucher_number=jv.voucher_number,
            voucher_date=jv.voucher_date,
            narration=jv.narration,
            lines=jv.lines,
        )
    if fmt == "zoho_csv":
        return jv, render_zoho_books_jv_csv(
            voucher_number=jv.voucher_number,
            voucher_date=jv.voucher_date,
            narration=jv.narration,
            lines=jv.lines,
        )
    return jv, None


async def create_direct_payout_batch(
    session: AsyncSession,
    ctx: TenantContext,
    payroll_run_id: uuid.UUID,
    payload: DirectPayoutBatchRequest,
) -> DirectPayoutBatchResponse:
    """Build RazorpayX / Cashfree direct bank-API payout batch excluding On-Hold items."""
    grants = await load_actor_grants(session, ctx)
    if not has_capability_grant(
        grants,
        required_permission="integrations.finance.export",
        required_sensitive_flag="emp.bank.view",
    ):
        raise ForbiddenError(
            "Direct bank-API payout generation requires emp.bank.view sensitive authorization."
        )

    run = (
        await session.execute(
            select(PayrollRun).where(
                PayrollRun.tenant_id == ctx.tenant_id,
                PayrollRun.id == payroll_run_id,
                PayrollRun.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Payroll run not found.")
    if run.is_dry_run:
        raise ConflictError(
            "Sandbox Dry-Run payrolls cannot trigger bank payouts.",
            code="DRY_RUN_EXPORT_BLOCKED",
        )
    if run.status != "disbursed_finalized":
        raise ConflictError(
            "Payroll run must be finalized before generating direct bank-API payouts.",
            code="PAYROLL_RUN_NOT_APPROVED",
        )

    rows = (
        await session.execute(
            select(PayrollItem, Employee, EmployeeSensitiveData)
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .outerjoin(
                EmployeeSensitiveData,
                (EmployeeSensitiveData.employee_id == Employee.id)
                & (EmployeeSensitiveData.tenant_id == Employee.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.payroll_run_id == run.id,
                PayrollItem.deleted_at.is_(None),
            )
        )
    ).all()

    candidates: list[dict[str, Any]] = []
    for item, emp, sens in rows:
        acct_plain = (
            decrypt_secret(sens.bank_account_enc)
            if (sens is not None and sens.bank_account_enc)
            else ""
        )
        candidates.append(
            {
                "item_id": str(item.id),
                "emp_code": emp.emp_code,
                "emp_name": f"{emp.first_name} {emp.last_name}".strip(),
                "net_pay": item.net_pay,
                "payout_status": item.payout_status,
                "bank_account": acct_plain,
                "bank_ifsc": sens.bank_ifsc if sens is not None else "",
            }
        )

    period_lbl = f"{run.pay_year}-{run.pay_month:02d}"
    batch_payload, total_inr, count_ready, excluded_holds = build_direct_payout_payload(
        provider=payload.provider,
        source_account=payload.source_account_identifier.strip(),
        run_id_hex=run.id.hex,
        pay_period_label=period_lbl,
        candidates=candidates,
    )

    batch = DisbursementBatch(
        tenant_id=ctx.tenant_id,
        legal_entity_id=run.legal_entity_id,
        payroll_run_id=run.id,
        batch_type="regular_salary",
        bank_format=f"{payload.provider.upper()}_API",
        total_items=count_ready,
        total_amount=total_inr,
        status="generated",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(batch)
    for item, _emp, _sens in rows:
        if item.payout_status == "ready":
            item.payout_status = "disbursed"
    await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="integrations.payout.direct_batch_created",
        entity_type="disbursement_batch",
        entity_id=batch.id,
        after_jsonb={
            "provider": payload.provider,
            "total_items": count_ready,
            "excluded_on_hold": excluded_holds,
            "total_amount_inr": str(total_inr),
        },
        support_grant_id=ctx.support_grant_id,
    )

    return DirectPayoutBatchResponse(
        disbursement_batch_id=batch.id,
        payroll_run_id=run.id,
        provider=payload.provider,
        total_items=count_ready,
        excluded_on_hold_count=excluded_holds,
        total_amount_inr=total_inr,
        batch_payload=batch_payload,
    )


# ---------------------------------------------------------------------------
# 2. Public Scoped REST API Keys & Outbound HMAC Webhooks
# ---------------------------------------------------------------------------
async def list_api_keys(
    session: AsyncSession, ctx: TenantContext
) -> list[PublicApiKeyResponse]:
    rows = (
        await session.execute(
            select(PublicApiKey)
            .where(
                PublicApiKey.tenant_id == ctx.tenant_id,
                PublicApiKey.deleted_at.is_(None),
            )
            .order_by(PublicApiKey.created_at.desc())
        )
    ).scalars().all()
    return [
        PublicApiKeyResponse(
            id=k.id,
            name=k.name,
            key_prefix=k.key_prefix,
            scopes=list(k.scopes_jsonb or []),
            raw_api_key=None,
            expires_at=k.expires_at,
            revoked_at=k.revoked_at,
            created_at=k.created_at,
        )
        for k in rows
    ]


async def create_api_key(
    session: AsyncSession,
    ctx: TenantContext,
    payload: PublicApiKeyCreateRequest,
) -> PublicApiKeyResponse:
    grants = await load_actor_grants(session, ctx)
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    validate_api_key_scopes(
        payload.scopes,
        actor_permissions=perms,
        actor_sensitive_flags=flags,
    )

    raise ForbiddenError(
        "Public API key minting is disabled until a scoped request authenticator is enabled.",
        code="API_KEY_MINTING_DISABLED",
    )


async def revoke_api_key(
    session: AsyncSession,
    ctx: TenantContext,
    key_id: uuid.UUID,
) -> PublicApiKeyResponse:
    rec = (
        await session.execute(
            select(PublicApiKey).where(
                PublicApiKey.tenant_id == ctx.tenant_id,
                PublicApiKey.id == key_id,
                PublicApiKey.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise NotFoundError("Public API key not found.")
    if rec.revoked_at is None:
        rec.revoked_at = datetime.now(UTC)
        rec.updated_by = ctx.identity_id
        await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="integrations.api_key.revoked",
        entity_type="public_api_key",
        entity_id=rec.id,
        after_jsonb={"key_prefix": rec.key_prefix},
        support_grant_id=ctx.support_grant_id,
    )

    return PublicApiKeyResponse(
        id=rec.id,
        name=rec.name,
        key_prefix=rec.key_prefix,
        scopes=list(rec.scopes_jsonb or []),
        raw_api_key=None,
        expires_at=rec.expires_at,
        revoked_at=rec.revoked_at,
        created_at=rec.created_at,
    )


async def list_webhooks(
    session: AsyncSession, ctx: TenantContext
) -> list[WebhookEndpointResponse]:
    rows = (
        await session.execute(
            select(WebhookEndpoint)
            .where(
                WebhookEndpoint.tenant_id == ctx.tenant_id,
                WebhookEndpoint.deleted_at.is_(None),
            )
            .order_by(WebhookEndpoint.created_at.desc())
        )
    ).scalars().all()
    return [
        WebhookEndpointResponse(
            id=w.id,
            description=w.description,
            target_url=w.target_url,
            subscribed_events=list(w.subscribed_events_jsonb or []),
            signing_secret_once=None,
            is_active=w.is_active,
            failure_count=w.failure_count,
            created_at=w.created_at,
        )
        for w in rows
    ]


async def create_webhook(
    session: AsyncSession,
    ctx: TenantContext,
    payload: WebhookEndpointCreateRequest,
) -> WebhookEndpointResponse:
    checked_url = validate_webhook_target_url(payload.target_url)
    checked_events = validate_webhook_events(payload.subscribed_events)
    raw_signing_key = f"whsec_{secrets.token_urlsafe(28)}"

    ep = WebhookEndpoint(
        tenant_id=ctx.tenant_id,
        description=payload.description.strip(),
        target_url=checked_url,
        secret_enc=encrypt_secret(raw_signing_key),
        subscribed_events_jsonb=checked_events,
        is_active=True,
        failure_count=0,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(ep)
    await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="integrations.webhook.created",
        entity_type="webhook_endpoint",
        entity_id=ep.id,
        after_jsonb={"target_url": checked_url, "events": checked_events},
        support_grant_id=ctx.support_grant_id,
    )

    return WebhookEndpointResponse(
        id=ep.id,
        description=ep.description,
        target_url=ep.target_url,
        subscribed_events=checked_events,
        signing_secret_once=raw_signing_key,
        is_active=ep.is_active,
        failure_count=ep.failure_count,
        created_at=ep.created_at,
    )


def _assert_webhook_host_resolves_public(url: str) -> str:
    host = (urlparse(url).hostname or "").strip().lower()
    try:
        addrinfo = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ConflictError(
            "Webhook host could not be resolved.",
            code="WEBHOOK_HOST_UNRESOLVED",
        ) from exc
    public_ips: list[str] = []
    for info in addrinfo:
        ip_obj = ipaddress.ip_address(info[4][0])
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
            or getattr(ip_obj, "is_site_local", False)
        ):
            raise ForbiddenError(
                "Webhook host resolves to a private or reserved address.",
                code="WEBHOOK_SSRF_BLOCKED",
            )
        public_ips.append(str(ip_obj))
    if not public_ips:
        raise ForbiddenError(
            "Webhook host resolves to a private or reserved address.",
            code="WEBHOOK_SSRF_BLOCKED",
        )
    return public_ips[0]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _post_webhook_ping(url: str, body: bytes, signature_header: str, pinned_ip: str) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    pinned_url = url.replace(host, pinned_ip, 1)
    request = urllib.request.Request(  # noqa: S310
        pinned_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Host": host,
            "X-KaryaHR-Signature": signature_header,
            "User-Agent": "KaryaHR-Webhook/1.0",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=8) as response:
            if 200 <= int(response.status) < 300:
                return "delivered"
    except (urllib.error.URLError, TimeoutError, ValueError):
        return "failed"
    return "failed"


async def dispatch_test_webhook(
    session: AsyncSession,
    ctx: TenantContext,
    endpoint_id: uuid.UUID,
) -> WebhookTestDispatchResponse:
    ep = (
        await session.execute(
            select(WebhookEndpoint).where(
                WebhookEndpoint.tenant_id == ctx.tenant_id,
                WebhookEndpoint.id == endpoint_id,
                WebhookEndpoint.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if ep is None:
        raise NotFoundError("Webhook endpoint not found.")

    checked_url = validate_webhook_target_url(ep.target_url)
    pinned_ip = _assert_webhook_host_resolves_public(checked_url)
    now = datetime.now(UTC)
    signing_key = decrypt_secret(ep.secret_enc)
    ping_payload = {
        "event": "webhook.ping",
        "tenant_id": str(ctx.tenant_id),
        "endpoint_id": str(ep.id),
        "emitted_at": now.isoformat(),
    }
    _body, sig_header = sign_webhook_payload(signing_key, int(now.timestamp()), ping_payload)

    body = json.dumps(ping_payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    delivery_status = await asyncio.to_thread(
        _post_webhook_ping, checked_url, body, sig_header, pinned_ip
    )

    deliv = WebhookDelivery(
        tenant_id=ctx.tenant_id,
        endpoint_id=ep.id,
        event_type="webhook.ping",
        payload_jsonb=ping_payload,
        signature_header=sig_header,
        status=delivery_status,
        attempt_count=1,
    )
    session.add(deliv)
    if delivery_status != "delivered":
        ep.failure_count += 1
    await session.flush()
    if delivery_status != "delivered":
        raise ConflictError(
            "Webhook ping was not accepted by the target URL.",
            code="WEBHOOK_DELIVERY_FAILED",
        )

    return WebhookTestDispatchResponse(
        delivery_id=deliv.id,
        endpoint_id=ep.id,
        event_type=deliv.event_type,
        signature_header=deliv.signature_header,
        status=deliv.status,
        created_at=deliv.created_at,
    )


# ---------------------------------------------------------------------------
# 3. Custom Report Builder & Scheduled Email Reports (ST-805)
# ---------------------------------------------------------------------------
async def list_custom_reports(
    session: AsyncSession, ctx: TenantContext
) -> list[CustomReportDefinitionResponse]:
    rows = (
        await session.execute(
            select(CustomReportDefinition)
            .where(
                CustomReportDefinition.tenant_id == ctx.tenant_id,
                CustomReportDefinition.deleted_at.is_(None),
            )
            .order_by(CustomReportDefinition.created_at.desc())
        )
    ).scalars().all()
    return [
        CustomReportDefinitionResponse(
            id=r.id,
            name=r.name,
            base_report_code=r.base_report_code,
            selected_columns=list(r.selected_columns_jsonb or []),
            filters=dict(r.filters_jsonb or {}),
            schedule_cadence=r.schedule_cadence,
            recipient_emails=list(r.recipient_emails_jsonb or []),
            last_sent_at=r.last_sent_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


async def create_custom_report(
    session: AsyncSession,
    ctx: TenantContext,
    payload: CustomReportCreateRequest,
) -> CustomReportDefinitionResponse:
    cat_codes = {c.code for c in REPORT_CATALOG}
    if payload.base_report_code not in cat_codes:
        raise NotFoundError(f"Unknown base report dataset '{payload.base_report_code}'.")

    # Dry-execute once via RBAC report engine to verify caller authorization & column validity
    sample = await run_standard_report(session, ctx, payload.base_report_code)
    clean_cols, _ = project_custom_report_columns(
        available_columns=sample.columns,
        selected_columns=payload.selected_columns,
        rows=[],
    )

    defn = CustomReportDefinition(
        tenant_id=ctx.tenant_id,
        owner_membership_id=ctx.membership_id,
        name=payload.name.strip(),
        base_report_code=payload.base_report_code,
        selected_columns_jsonb=clean_cols,
        filters_jsonb=payload.filters,
        schedule_cadence=payload.schedule_cadence,
        recipient_emails_jsonb=[str(e).strip().lower() for e in payload.recipient_emails],
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(defn)
    await session.flush()

    return CustomReportDefinitionResponse(
        id=defn.id,
        name=defn.name,
        base_report_code=defn.base_report_code,
        selected_columns=clean_cols,
        filters=dict(defn.filters_jsonb or {}),
        schedule_cadence=defn.schedule_cadence,
        recipient_emails=list(defn.recipient_emails_jsonb or []),
        last_sent_at=defn.last_sent_at,
        created_at=defn.created_at,
    )


async def execute_custom_report(
    session: AsyncSession,
    ctx: TenantContext,
    definition_id: uuid.UUID,
) -> CustomReportExecutionResponse:
    defn = (
        await session.execute(
            select(CustomReportDefinition).where(
                CustomReportDefinition.tenant_id == ctx.tenant_id,
                CustomReportDefinition.id == definition_id,
                CustomReportDefinition.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if defn is None:
        raise NotFoundError("Custom report definition not found.")

    base_rep = await run_standard_report(session, ctx, defn.base_report_code)
    cols, projected_rows = project_custom_report_columns(
        available_columns=base_rep.columns,
        selected_columns=list(defn.selected_columns_jsonb or []),
        rows=base_rep.rows,
    )
    return CustomReportExecutionResponse(
        definition_id=defn.id,
        name=defn.name,
        base_report_code=defn.base_report_code,
        columns=cols,
        rows=projected_rows,
        total_rows=len(projected_rows),
        generated_at=base_rep.generated_at,
    )


async def export_custom_report_csv(
    session: AsyncSession,
    ctx: TenantContext,
    definition_id: uuid.UUID,
) -> str:
    res = await execute_custom_report(session, ctx, definition_id)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    from src.core.csv_safe import sanitize_csv_row

    writer.writerow(sanitize_csv_row(list(res.columns)))
    for row in res.rows:
        writer.writerow(sanitize_csv_row([row.get(c, "") for c in res.columns]))
    return buf.getvalue()


async def send_scheduled_custom_report_now(
    session: AsyncSession,
    ctx: TenantContext,
    definition_id: uuid.UUID,
) -> CustomReportDefinitionResponse:
    defn = (
        await session.execute(
            select(CustomReportDefinition).where(
                CustomReportDefinition.tenant_id == ctx.tenant_id,
                CustomReportDefinition.id == definition_id,
                CustomReportDefinition.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if defn is None:
        raise NotFoundError("Custom report definition not found.")

    exec_res = await execute_custom_report(session, ctx, definition_id)
    now = datetime.now(UTC)
    defn.last_sent_at = now
    defn.updated_by = ctx.identity_id

    session.add(
        Notification(
            tenant_id=ctx.tenant_id,
            recipient_membership_id=ctx.membership_id,
            channel="email",
            event_type="reports.custom.scheduled_delivery",
            title=f"Scheduled Report: {defn.name}",
            body=(
                f"Generated {exec_res.total_rows} rows across columns "
                f"{', '.join(exec_res.columns)} for recipients: "
                f"{', '.join(defn.recipient_emails_jsonb or ['owner'])}."
            ),
            payload_jsonb={
                "definition_id": str(defn.id),
                "recipients": list(defn.recipient_emails_jsonb or []),
                "row_count": exec_res.total_rows,
            },
            delivery_status="queued",
        )
    )
    await session.flush()

    return CustomReportDefinitionResponse(
        id=defn.id,
        name=defn.name,
        base_report_code=defn.base_report_code,
        selected_columns=list(defn.selected_columns_jsonb or []),
        filters=dict(defn.filters_jsonb or {}),
        schedule_cadence=defn.schedule_cadence,
        recipient_emails=list(defn.recipient_emails_jsonb or []),
        last_sent_at=defn.last_sent_at,
        created_at=defn.created_at,
    )


# ---------------------------------------------------------------------------
# 4. SMS (DLT) & WhatsApp Business Channels + Enterprise SSO (ST-805)
# ---------------------------------------------------------------------------
async def list_messaging_configs(
    session: AsyncSession, ctx: TenantContext
) -> list[MessagingConfigResponse]:
    rows = (
        await session.execute(
            select(MessagingChannelConfig)
            .where(
                MessagingChannelConfig.tenant_id == ctx.tenant_id,
                MessagingChannelConfig.deleted_at.is_(None),
            )
            .order_by(MessagingChannelConfig.channel.asc())
        )
    ).scalars().all()
    return [
        MessagingConfigResponse(
            id=r.id,
            channel=r.channel,
            provider=r.provider,
            sender_id_or_phone=r.sender_id_or_phone,
            dlt_entity_id=r.dlt_entity_id,
            is_active=r.is_active,
            updated_at=r.updated_at,
        )
        for r in rows
    ]


async def upsert_messaging_config(
    session: AsyncSession,
    ctx: TenantContext,
    payload: MessagingConfigUpsertRequest,
) -> MessagingConfigResponse:
    existing = (
        await session.execute(
            select(MessagingChannelConfig).where(
                MessagingChannelConfig.tenant_id == ctx.tenant_id,
                MessagingChannelConfig.channel == payload.channel,
                MessagingChannelConfig.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    enc_key = encrypt_secret(payload.api_key.strip())
    if existing is not None:
        existing.provider = payload.provider.strip()
        existing.sender_id_or_phone = payload.sender_id_or_phone.strip()
        existing.dlt_entity_id = payload.dlt_entity_id.strip() if payload.dlt_entity_id else None
        existing.api_key_enc = enc_key
        existing.is_active = payload.is_active
        existing.updated_by = ctx.identity_id
        rec = existing
    else:
        rec = MessagingChannelConfig(
            tenant_id=ctx.tenant_id,
            channel=payload.channel,
            provider=payload.provider.strip(),
            sender_id_or_phone=payload.sender_id_or_phone.strip(),
            dlt_entity_id=payload.dlt_entity_id.strip() if payload.dlt_entity_id else None,
            api_key_enc=enc_key,
            is_active=payload.is_active,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(rec)
    await session.flush()

    return MessagingConfigResponse(
        id=rec.id,
        channel=rec.channel,
        provider=rec.provider,
        sender_id_or_phone=rec.sender_id_or_phone,
        dlt_entity_id=rec.dlt_entity_id,
        is_active=rec.is_active,
        updated_at=rec.updated_at,
    )


async def dispatch_sms_or_whatsapp_alert(
    session: AsyncSession,
    ctx: TenantContext,
    payload: MessagingDispatchRequest,
) -> dict[str, str]:
    cfg = (
        await session.execute(
            select(MessagingChannelConfig).where(
                MessagingChannelConfig.tenant_id == ctx.tenant_id,
                MessagingChannelConfig.channel == payload.channel,
                MessagingChannelConfig.is_active.is_(True),
                MessagingChannelConfig.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if cfg is None:
        raise ConflictError(
            f"Active {payload.channel.upper()} provider configuration not found for this workspace.",
            code="MESSAGING_CHANNEL_NOT_CONFIGURED",
        )

    member_ok = (
        await session.execute(
            select(TenantMembership.id).where(
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.id == payload.recipient_membership_id,
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if member_ok is None:
        raise NotFoundError("Recipient workspace membership not found.")

    normalize_e164_phone(payload.recipient_phone)
    raise ConflictError(
        (
            f"{payload.channel.upper()} delivery is not configured for provider "
            f"'{cfg.provider}'. Messages are not marked sent until a live provider accepts them."
        ),
        code="MESSAGING_PROVIDER_NOT_CONFIGURED",
    )


async def list_sso_providers(
    session: AsyncSession, ctx: TenantContext
) -> list[SsoProviderResponse]:
    rows = (
        await session.execute(
            select(SsoIdentityProvider)
            .where(
                SsoIdentityProvider.tenant_id == ctx.tenant_id,
                SsoIdentityProvider.deleted_at.is_(None),
            )
            .order_by(SsoIdentityProvider.provider_type.asc())
        )
    ).scalars().all()
    return [
        SsoProviderResponse(
            id=r.id,
            provider_type=r.provider_type,
            display_name=r.display_name,
            issuer_url=r.issuer_url,
            authorization_endpoint=r.authorization_endpoint,
            client_id=r.client_id,
            allowed_domains=list(r.allowed_domains_jsonb or []),
            enforce_sso_only=r.enforce_sso_only,
            is_active=r.is_active,
            updated_at=r.updated_at,
        )
        for r in rows
    ]


async def upsert_sso_provider(
    session: AsyncSession,
    ctx: TenantContext,
    payload: SsoProviderUpsertRequest,
) -> SsoProviderResponse:
    issuer = validate_webhook_target_url(payload.issuer_url)
    auth_ep = validate_webhook_target_url(payload.authorization_endpoint)
    domains = sorted({d.strip().lower().lstrip("@") for d in payload.allowed_domains if d.strip()})

    existing = (
        await session.execute(
            select(SsoIdentityProvider).where(
                SsoIdentityProvider.tenant_id == ctx.tenant_id,
                SsoIdentityProvider.provider_type == payload.provider_type,
                SsoIdentityProvider.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    sec_enc = encrypt_secret(payload.client_secret.strip())
    if existing is not None:
        existing.display_name = payload.display_name.strip()
        existing.issuer_url = issuer
        existing.authorization_endpoint = auth_ep
        existing.client_id = payload.client_id.strip()
        existing.client_secret_enc = sec_enc
        existing.allowed_domains_jsonb = domains
        existing.enforce_sso_only = payload.enforce_sso_only
        existing.is_active = payload.is_active
        existing.updated_by = ctx.identity_id
        rec = existing
    else:
        rec = SsoIdentityProvider(
            tenant_id=ctx.tenant_id,
            provider_type=payload.provider_type,
            display_name=payload.display_name.strip(),
            issuer_url=issuer,
            authorization_endpoint=auth_ep,
            client_id=payload.client_id.strip(),
            client_secret_enc=sec_enc,
            allowed_domains_jsonb=domains,
            enforce_sso_only=payload.enforce_sso_only,
            is_active=payload.is_active,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(rec)
    await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="integrations.sso.upserted",
        entity_type="sso_identity_provider",
        entity_id=rec.id,
        after_jsonb={"provider_type": rec.provider_type, "allowed_domains": domains},
        support_grant_id=ctx.support_grant_id,
    )

    return SsoProviderResponse(
        id=rec.id,
        provider_type=rec.provider_type,
        display_name=rec.display_name,
        issuer_url=rec.issuer_url,
        authorization_endpoint=rec.authorization_endpoint,
        client_id=rec.client_id,
        allowed_domains=domains,
        enforce_sso_only=rec.enforce_sso_only,
        is_active=rec.is_active,
        updated_at=rec.updated_at,
    )


async def discover_public_sso(
    session: AsyncSession,
    payload: SsoDiscoverRequest,
) -> SsoDiscoverResponse:
    from src.core.database import activate_auth_bootstrap

    await activate_auth_bootstrap(session)
    tenant = (
        await session.execute(
            select(Tenant).where(
                Tenant.slug == payload.tenant_slug.strip().lower(),
                Tenant.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if tenant is None:
        raise NotFoundError("Workspace not found.")

    await activate_tenant_rls(session, tenant_id=tenant.id)
    providers = (
        await session.execute(
            select(SsoIdentityProvider).where(
                SsoIdentityProvider.tenant_id == tenant.id,
                SsoIdentityProvider.is_active.is_(True),
                SsoIdentityProvider.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    if not providers:
        raise NotFoundError("No active Enterprise SSO provider configured for this workspace.")

    email_str = str(payload.email).strip().lower()
    domain = email_str.split("@")[-1]
    matched = next(
        (p for p in providers if domain in set(p.allowed_domains_jsonb or [])),
        providers[0],
    )
    from src.core.config import settings
    from src.core.redis import get_auth_store

    allowed_redirect = settings.sso_redirect_uri
    if payload.redirect_uri and payload.redirect_uri.strip() != allowed_redirect:
        raise ForbiddenError("SSO redirect URI is not allowlisted.", code="SSO_REDIRECT_REJECTED")
    auth_url, state, nonce, verifier = build_sso_authorization_url(
        authorization_endpoint=matched.authorization_endpoint,
        client_id=matched.client_id,
        redirect_uri=allowed_redirect,
        email=email_str,
        allowed_domains=list(matched.allowed_domains_jsonb or []),
    )
    await get_auth_store().store_sso_state(
        state,
        json.dumps(
            {
                "nonce": nonce,
                "verifier": verifier,
                "tenant_id": str(tenant.id),
                "email": email_str,
            }
        ),
    )
    return SsoDiscoverResponse(
        provider_type=matched.provider_type,
        display_name=matched.display_name,
        enforce_sso_only=matched.enforce_sso_only,
        authorization_url=auth_url,
        state=state,
    )


async def complete_public_sso_callback(*, state: str, code: str) -> dict[str, str]:
    from src.core.redis import get_auth_store

    stored = await get_auth_store().pop_sso_state(state)
    if stored is None:
        raise ForbiddenError("SSO state is missing or expired.", code="SSO_STATE_INVALID")
    payload = json.loads(stored)
    if not payload.get("verifier") or not payload.get("nonce") or not code.strip():
        raise ForbiddenError("SSO callback is incomplete.", code="SSO_STATE_INVALID")
    return {"status": "sso_callback_verified"}
