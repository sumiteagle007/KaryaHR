"""FastAPI router for Enterprise Finance Sync, API Keys/Webhooks, Custom Reports, Messaging & SSO."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import TenantContext, get_platform_db
from src.identity.dependencies import get_tenant_db, require_permission
from src.integrations import service
from src.integrations.schemas import (
    CustomReportCreateRequest,
    CustomReportDefinitionResponse,
    CustomReportExecutionResponse,
    DirectPayoutBatchRequest,
    DirectPayoutBatchResponse,
    JvFormatLiteral,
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

router = APIRouter(
    prefix="/integrations",
    tags=["Enterprise Integrations, Custom Reports & SSO (Version 2)"],
)


# ---------------------------------------------------------------------------
# 1. Tally Prime / Zoho Books Accounting Sync & Direct Bank-API Payouts
# ---------------------------------------------------------------------------
@router.get("/accounting/ledgers", response_model=list[LedgerMappingResponse])
async def get_accounting_ledgers(
    ctx: TenantContext = Depends(
        require_permission("integrations.finance.export", sensitive_flag="payroll.run.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[LedgerMappingResponse]:
    return await service.list_ledger_mappings(session, ctx)


@router.post(
    "/accounting/ledgers",
    response_model=LedgerMappingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def save_accounting_ledger(
    payload: LedgerMappingUpsertRequest,
    ctx: TenantContext = Depends(
        require_permission("integrations.finance.export", sensitive_flag="payroll.run.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> LedgerMappingResponse:
    return await service.upsert_ledger_mapping(session, ctx, payload)


@router.get(
    "/accounting/payroll-runs/{run_id}/journal-voucher",
    response_model=PayrollJournalVoucherResponse,
)
async def preview_payroll_journal_voucher(
    run_id: uuid.UUID,
    ctx: TenantContext = Depends(
        require_permission("integrations.finance.export", sensitive_flag="payroll.run.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PayrollJournalVoucherResponse:
    jv, _ = await service.export_payroll_jv_formatted(session, ctx, run_id, "json")
    return jv


@router.get("/accounting/payroll-runs/{run_id}/journal-voucher/download")
async def download_payroll_journal_voucher_file(
    run_id: uuid.UUID,
    fmt: JvFormatLiteral = Query(default="tally_xml"),
    ctx: TenantContext = Depends(
        require_permission("integrations.finance.export", sensitive_flag="payroll.run.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> Response:
    eff_fmt = "tally_xml" if fmt == "json" else fmt
    jv, raw_text = await service.export_payroll_jv_formatted(session, ctx, run_id, eff_fmt)
    assert raw_text is not None
    if eff_fmt == "tally_xml":
        return Response(
            content=raw_text,
            media_type="application/xml",
            headers={
                "Content-Disposition": f'attachment; filename="{jv.voucher_number}_tally.xml"'
            },
        )
    return Response(
        content=raw_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{jv.voucher_number}_zoho.csv"'},
    )


@router.post(
    "/payouts/payroll-runs/{run_id}/direct-batch",
    response_model=DirectPayoutBatchResponse,
    status_code=status.HTTP_201_CREATED,
)
async def generate_direct_payout_batch(
    run_id: uuid.UUID,
    payload: DirectPayoutBatchRequest,
    ctx: TenantContext = Depends(
        require_permission("integrations.finance.export", sensitive_flag="payroll.run.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> DirectPayoutBatchResponse:
    return await service.create_direct_payout_batch(session, ctx, run_id, payload)


# ---------------------------------------------------------------------------
# 2. Public Scoped REST API Keys & Outbound HMAC Webhooks
# ---------------------------------------------------------------------------
@router.get("/api-keys", response_model=list[PublicApiKeyResponse])
async def get_public_api_keys(
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[PublicApiKeyResponse]:
    return await service.list_api_keys(session, ctx)


@router.post(
    "/api-keys",
    response_model=PublicApiKeyResponse,
    status_code=status.HTTP_201_CREATED,
)
async def mint_public_api_key(
    payload: PublicApiKeyCreateRequest,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PublicApiKeyResponse:
    return await service.create_api_key(session, ctx, payload)


@router.post("/api-keys/{key_id}/revoke", response_model=PublicApiKeyResponse)
async def revoke_public_api_key(
    key_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PublicApiKeyResponse:
    return await service.revoke_api_key(session, ctx, key_id)


@router.get("/webhooks", response_model=list[WebhookEndpointResponse])
async def get_webhook_endpoints(
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[WebhookEndpointResponse]:
    return await service.list_webhooks(session, ctx)


@router.post(
    "/webhooks",
    response_model=WebhookEndpointResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_webhook_endpoint(
    payload: WebhookEndpointCreateRequest,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> WebhookEndpointResponse:
    return await service.create_webhook(session, ctx, payload)


@router.post(
    "/webhooks/{endpoint_id}/test",
    response_model=WebhookTestDispatchResponse,
)
async def send_test_webhook_ping(
    endpoint_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> WebhookTestDispatchResponse:
    return await service.dispatch_test_webhook(session, ctx, endpoint_id)


# ---------------------------------------------------------------------------
# 3. Custom Report Builder & Scheduled Email Reports
# ---------------------------------------------------------------------------
@router.get("/custom-reports", response_model=list[CustomReportDefinitionResponse])
async def get_custom_report_definitions(
    ctx: TenantContext = Depends(require_permission("reports.custom.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[CustomReportDefinitionResponse]:
    return await service.list_custom_reports(session, ctx)


@router.post(
    "/custom-reports",
    response_model=CustomReportDefinitionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def save_custom_report_definition(
    payload: CustomReportCreateRequest,
    ctx: TenantContext = Depends(require_permission("reports.custom.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> CustomReportDefinitionResponse:
    return await service.create_custom_report(session, ctx, payload)


@router.get(
    "/custom-reports/{definition_id}/run",
    response_model=CustomReportExecutionResponse,
)
async def run_saved_custom_report(
    definition_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("reports.custom.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> CustomReportExecutionResponse:
    return await service.execute_custom_report(session, ctx, definition_id)


@router.get(
    "/custom-reports/{definition_id}/export.csv",
    response_class=PlainTextResponse,
)
async def download_custom_report_csv(
    definition_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("reports.custom.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PlainTextResponse:
    csv_text = await service.export_custom_report_csv(session, ctx, definition_id)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="custom_report_{definition_id}.csv"'
        },
    )


@router.post(
    "/custom-reports/{definition_id}/send-scheduled",
    response_model=CustomReportDefinitionResponse,
)
async def trigger_scheduled_report_email(
    definition_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("reports.custom.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> CustomReportDefinitionResponse:
    return await service.send_scheduled_custom_report_now(session, ctx, definition_id)


# ---------------------------------------------------------------------------
# 4. SMS / WhatsApp Business Alerts & Enterprise SSO (OIDC / SAML 2.0)
# ---------------------------------------------------------------------------
@router.get("/messaging/channels", response_model=list[MessagingConfigResponse])
async def get_messaging_channels(
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[MessagingConfigResponse]:
    return await service.list_messaging_configs(session, ctx)


@router.post("/messaging/channels", response_model=MessagingConfigResponse)
async def configure_messaging_channel(
    payload: MessagingConfigUpsertRequest,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> MessagingConfigResponse:
    return await service.upsert_messaging_config(session, ctx, payload)


@router.post("/messaging/send")
async def send_messaging_alert(
    payload: MessagingDispatchRequest,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> dict[str, str]:
    return await service.dispatch_sms_or_whatsapp_alert(session, ctx, payload)


@router.get("/sso/providers", response_model=list[SsoProviderResponse])
async def get_sso_providers(
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[SsoProviderResponse]:
    return await service.list_sso_providers(session, ctx)


@router.post("/sso/providers", response_model=SsoProviderResponse)
async def configure_sso_provider(
    payload: SsoProviderUpsertRequest,
    ctx: TenantContext = Depends(require_permission("integrations.manage")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> SsoProviderResponse:
    return await service.upsert_sso_provider(session, ctx, payload)


@router.post("/public/sso/discover", response_model=SsoDiscoverResponse)
async def discover_enterprise_sso(
    payload: SsoDiscoverRequest,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
) -> SsoDiscoverResponse:
    return await service.discover_public_sso(session, payload)


@router.get("/public/sso/callback")
async def enterprise_sso_callback(state: str, code: str) -> dict[str, str]:
    return await service.complete_public_sso_callback(state=state, code=code)
