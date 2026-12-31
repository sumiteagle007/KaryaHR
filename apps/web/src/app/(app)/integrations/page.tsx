"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Copy,
  FileDown,
  FileSpreadsheet,
  KeyRound,
  Lock,
  MailCheck,
  MessageCircle,
  Play,
  Plus,
  Send,
  ShieldOff,
  Webhook,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { copyToClipboard } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface PayrollRunOption {
  id: string;
  pay_year: number;
  pay_month: number;
  is_dry_run: boolean;
  status: string;
  total_employees: number;
  total_net: string;
}

interface LedgerMappingRow {
  id: string;
  legal_entity_id: string;
  component_code: string;
  ledger_name: string;
  account_code: string | null;
  entry_side: string;
}

interface JournalVoucherLine {
  component_code: string;
  ledger_name: string;
  account_code: string | null;
  entry_side: "debit" | "credit";
  amount: string;
}

interface JournalVoucherPreview {
  payroll_run_id: string;
  voucher_number: string;
  voucher_date: string;
  narration: string;
  total_debits: string;
  total_credits: string;
  is_balanced: boolean;
  lines: JournalVoucherLine[];
}

interface DirectPayoutResult {
  disbursement_batch_id: string;
  payroll_run_id: string;
  provider: string;
  total_items: number;
  excluded_on_hold_count: number;
  total_amount_inr: string;
}

interface ApiKeyRow {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  raw_api_key?: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

interface WebhookRow {
  id: string;
  description: string;
  target_url: string;
  subscribed_events: string[];
  signing_secret_once?: string | null;
  is_active: boolean;
  failure_count: number;
  created_at: string;
}

interface ReportCatalogOption {
  code: string;
  name: string;
  category: string;
}

interface CustomReportRow {
  id: string;
  name: string;
  base_report_code: string;
  selected_columns: string[];
  schedule_cadence: string | null;
  recipient_emails: string[];
  last_sent_at: string | null;
  created_at: string;
}

interface CustomReportRunResult {
  definition_id: string;
  name: string;
  base_report_code: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  total_rows: number;
  generated_at: string;
}

interface MessagingConfigRow {
  id: string;
  channel: string;
  provider: string;
  sender_id_or_phone: string;
  dlt_entity_id: string | null;
  is_active: boolean;
  updated_at: string;
}

interface SsoProviderRow {
  id: string;
  provider_type: string;
  display_name: string;
  issuer_url: string;
  authorization_endpoint: string;
  client_id: string;
  allowed_domains: string[];
  enforce_sso_only: boolean;
  is_active: boolean;
  updated_at: string;
}

const DATASET_DEFAULT_COLUMNS: Record<string, string> = {
  headcount_workforce:
    "emp_code, full_name, department, designation, status, doj",
  new_joiners: "emp_code, full_name, branch, department, doj",
  probation_doc_expiry: "alert_type, emp_code, full_name, due_date, detail",
  attendance_register:
    "emp_code, full_name, work_date, status, worked_mins, late_mins, overtime_mins",
  leave_utilization:
    "emp_code, full_name, leave_code, opening, accrued, used, available",
  payroll_cost_register:
    "period, status, total_employees, total_gross, total_net",
  statutory_summary: "component_code, category, total_amount",
  exit_attrition:
    "emp_code, full_name, separation_type, calculated_lwd, status",
};

export default function IntegrationsPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canFinanceExport = Boolean(
    me?.permissions.includes("integrations.finance.export") &&
    me?.sensitive_flags.includes("payroll.run.view"),
  );
  const canCustomReports = Boolean(
    me?.permissions.includes("reports.custom.manage"),
  );
  const canManageIntegrations = Boolean(
    me?.permissions.includes("integrations.manage"),
  );
  const canBankView = Boolean(me?.sensitive_flags.includes("emp.bank.view"));

  const initialTab = canCustomReports
    ? "custom-reports"
    : canFinanceExport
      ? "finance"
      : "developer";
  const [tab, setTab] = React.useState<string>(initialTab);

  // Finance Sync state
  const [selectedRunId, setSelectedRunId] = React.useState("");
  const [payoutProvider, setPayoutProvider] = React.useState<
    "razorpayx" | "cashfree"
  >("razorpayx");
  const [sourceAcct, setSourceAcct] = React.useState("2323230099112233");
  const [latestPayout, setLatestPayout] =
    React.useState<DirectPayoutResult | null>(null);
  const [compCode, setCompCode] = React.useState("BASIC");
  const [ledgerName, setLedgerName] = React.useState(
    "Salaries & Wages - Basic",
  );
  const [acctCode, setAcctCode] = React.useState("5101");
  const [entrySide, setEntrySide] = React.useState<"debit" | "credit">("debit");

  // Custom Report state
  const [reportDrawerOpen, setReportDrawerOpen] = React.useState(false);
  const [crName, setCrName] = React.useState(
    "Weekly Active Workforce Snapshot",
  );
  const [crDataset, setCrDataset] = React.useState("headcount_workforce");
  const [crColsCsv, setCrColsCsv] = React.useState(
    DATASET_DEFAULT_COLUMNS.headcount_workforce,
  );
  const [crCadence, setCrCadence] =
    React.useState<string>("weekly_monday_0800");
  const [crEmailsCsv, setCrEmailsCsv] = React.useState("");
  const [previewResult, setPreviewResult] =
    React.useState<CustomReportRunResult | null>(null);

  // API Keys & Webhooks state
  const [keyName, setKeyName] = React.useState("ERP Attendance Bridge");
  const [keyScopesCsv, setKeyScopesCsv] = React.useState(
    "employees:read, attendance:read",
  );
  const [mintedKeyOnce, setMintedKeyOnce] = React.useState<string | null>(null);

  const [whDesc, setWhDesc] = React.useState(
    "Downstream IT Provisioning Webhook",
  );
  const [whUrl, setWhUrl] = React.useState(
    "https://hooks.example.com/karyahr/events",
  );
  const [whEventsCsv, setWhEventsCsv] = React.useState(
    "employee.created, employee.exited",
  );
  const [whSecretOnce, setWhSecretOnce] = React.useState<string | null>(null);

  // Messaging & SSO state
  const [msgChannel, setMsgChannel] = React.useState<"sms" | "whatsapp">(
    "whatsapp",
  );
  const [msgProvider, setMsgProvider] = React.useState("META_CLOUD");
  const [msgSender, setMsgSender] = React.useState("+919800000001");
  const [msgDlt, setMsgDlt] = React.useState("");
  const [msgApiKey, setMsgApiKey] = React.useState("");

  const [ssoType, setSsoType] = React.useState<
    "oidc_google" | "oidc_entra" | "oidc_custom" | "saml2"
  >("oidc_google");
  const [ssoName, setSsoName] = React.useState(
    "Google Workspace Corporate SSO",
  );
  const [ssoIssuer, setSsoIssuer] = React.useState(
    "https://accounts.google.com",
  );
  const [ssoAuthUrl, setSsoAuthUrl] = React.useState(
    "https://accounts.google.com/o/oauth2/v2/auth",
  );
  const [ssoClientId, setSsoClientId] = React.useState("");
  const [ssoClientSecret, setSsoClientSecret] = React.useState("");
  const [ssoDomainsCsv, setSsoDomainsCsv] = React.useState("company.com");
  const [ssoEnforce, setSsoEnforce] = React.useState(false);

  // Queries
  const runsQ = useQuery({
    queryKey: ["payroll", "runs", me?.tenant_id],
    enabled: Boolean(token && canFinanceExport && tab === "finance"),
    queryFn: () => apiFetch<PayrollRunOption[]>("/payroll/runs", { token }),
  });

  React.useEffect(() => {
    const eligible = (runsQ.data ?? []).filter(
      (r) =>
        !r.is_dry_run &&
        (r.status === "approved_pre_disbursement" ||
          r.status === "disbursed_finalized"),
    );
    if (!selectedRunId && eligible[0]) {
      setSelectedRunId(eligible[0].id);
    }
  }, [runsQ.data, selectedRunId]);

  const jvQ = useQuery({
    queryKey: ["integrations", "jv", me?.tenant_id, selectedRunId],
    enabled: Boolean(
      token && canFinanceExport && tab === "finance" && selectedRunId,
    ),
    queryFn: () =>
      apiFetch<JournalVoucherPreview>(
        `/integrations/accounting/payroll-runs/${selectedRunId}/journal-voucher`,
        { token },
      ),
  });

  const ledgersQ = useQuery({
    queryKey: ["integrations", "ledgers", me?.tenant_id],
    enabled: Boolean(token && canFinanceExport && tab === "finance"),
    queryFn: () =>
      apiFetch<LedgerMappingRow[]>("/integrations/accounting/ledgers", {
        token,
      }),
  });

  const catalogQ = useQuery({
    queryKey: ["reports", "catalog", me?.tenant_id],
    enabled: Boolean(token && canCustomReports && tab === "custom-reports"),
    queryFn: () =>
      apiFetch<ReportCatalogOption[]>("/reports/catalog", { token }),
  });

  const customReportsQ = useQuery({
    queryKey: ["integrations", "custom-reports", me?.tenant_id],
    enabled: Boolean(token && canCustomReports && tab === "custom-reports"),
    queryFn: () =>
      apiFetch<CustomReportRow[]>("/integrations/custom-reports", { token }),
  });

  const apiKeysQ = useQuery({
    queryKey: ["integrations", "api-keys", me?.tenant_id],
    enabled: Boolean(token && canManageIntegrations && tab === "developer"),
    queryFn: () => apiFetch<ApiKeyRow[]>("/integrations/api-keys", { token }),
  });

  const webhooksQ = useQuery({
    queryKey: ["integrations", "webhooks", me?.tenant_id],
    enabled: Boolean(token && canManageIntegrations && tab === "developer"),
    queryFn: () => apiFetch<WebhookRow[]>("/integrations/webhooks", { token }),
  });

  const messagingQ = useQuery({
    queryKey: ["integrations", "messaging", me?.tenant_id],
    enabled: Boolean(token && canManageIntegrations && tab === "channels-sso"),
    queryFn: () =>
      apiFetch<MessagingConfigRow[]>("/integrations/messaging/channels", {
        token,
      }),
  });

  const ssoQ = useQuery({
    queryKey: ["integrations", "sso", me?.tenant_id],
    enabled: Boolean(token && canManageIntegrations && tab === "channels-sso"),
    queryFn: () =>
      apiFetch<SsoProviderRow[]>("/integrations/sso/providers", { token }),
  });

  // Mutations
  const saveLedgerMut = useMutation({
    mutationFn: () =>
      apiFetch<LedgerMappingRow>("/integrations/accounting/ledgers", {
        method: "POST",
        token,
        body: JSON.stringify({
          component_code: compCode,
          ledger_name: ledgerName,
          account_code: acctCode || null,
          entry_side: entrySide,
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "ledgers"],
      });
      void queryClient.invalidateQueries({ queryKey: ["integrations", "jv"] });
      pushToast({ tone: "success", title: "GL ledger mapping saved." });
    },
  });

  const directPayoutMut = useMutation({
    mutationFn: () =>
      apiFetch<DirectPayoutResult>(
        `/integrations/payouts/payroll-runs/${selectedRunId}/direct-batch`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            provider: payoutProvider,
            source_account_identifier: sourceAcct,
          }),
        },
      ),
    onSuccess: (res) => {
      setLatestPayout(res);
      pushToast({
        tone: "success",
        title: `${res.provider.toUpperCase()} batch created (₹${res.total_amount_inr} across ${res.total_items} transfers).`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to build payout batch.",
      });
    },
  });

  const createCustomReportMut = useMutation({
    mutationFn: () =>
      apiFetch<CustomReportRow>("/integrations/custom-reports", {
        method: "POST",
        token,
        body: JSON.stringify({
          name: crName,
          base_report_code: crDataset,
          selected_columns: crColsCsv
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          schedule_cadence: crCadence || null,
          recipient_emails: crEmailsCsv
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      }),
    onSuccess: (created) => {
      setReportDrawerOpen(false);
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "custom-reports"],
      });
      pushToast({
        tone: "success",
        title: `Custom report "${created.name}" saved.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to save custom report.",
      });
    },
  });

  const runCustomReportMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch<CustomReportRunResult>(
        `/integrations/custom-reports/${id}/run`,
        { token },
      ),
    onSuccess: (res) => {
      setPreviewResult(res);
    },
  });

  const sendScheduledMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch<CustomReportRow>(
        `/integrations/custom-reports/${id}/send-scheduled`,
        {
          method: "POST",
          token,
        },
      ),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "custom-reports"],
      });
      pushToast({
        tone: "success",
        title: `Queued scheduled report email for "${res.name}".`,
      });
    },
  });

  const mintKeyMut = useMutation({
    mutationFn: () =>
      apiFetch<ApiKeyRow>("/integrations/api-keys", {
        method: "POST",
        token,
        body: JSON.stringify({
          name: keyName,
          scopes: keyScopesCsv
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          expires_in_days: 90,
        }),
      }),
    onSuccess: (res) => {
      setMintedKeyOnce(res.raw_api_key ?? null);
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "api-keys"],
      });
      pushToast({
        tone: "success",
        title: `API Key ${res.key_prefix}... minted.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Failed to mint API key.",
      });
    },
  });

  const revokeKeyMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/integrations/api-keys/${id}/revoke`, {
        method: "POST",
        token,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "api-keys"],
      });
      pushToast({ tone: "warning", title: "API key permanently revoked." });
    },
  });

  const createWebhookMut = useMutation({
    mutationFn: () =>
      apiFetch<WebhookRow>("/integrations/webhooks", {
        method: "POST",
        token,
        body: JSON.stringify({
          description: whDesc,
          target_url: whUrl,
          subscribed_events: whEventsCsv
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      }),
    onSuccess: (res) => {
      setWhSecretOnce(res.signing_secret_once ?? null);
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "webhooks"],
      });
      pushToast({
        tone: "success",
        title: "HTTPS Webhook endpoint registered.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Webhook registration blocked.",
      });
    },
  });

  const testWebhookMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch<{ signature_header: string }>(
        `/integrations/webhooks/${id}/test`,
        {
          method: "POST",
          token,
        },
      ),
    onSuccess: (res) => {
      pushToast({
        tone: "info",
        title: `Signed ping queued (${res.signature_header.slice(0, 28)}...).`,
      });
    },
  });

  const saveMessagingMut = useMutation({
    mutationFn: () =>
      apiFetch("/integrations/messaging/channels", {
        method: "POST",
        token,
        body: JSON.stringify({
          channel: msgChannel,
          provider: msgProvider,
          sender_id_or_phone: msgSender,
          dlt_entity_id: msgDlt || null,
          api_key: msgApiKey,
          is_active: true,
        }),
      }),
    onSuccess: () => {
      setMsgApiKey("");
      void queryClient.invalidateQueries({
        queryKey: ["integrations", "messaging"],
      });
      pushToast({
        tone: "success",
        title: `${msgChannel.toUpperCase()} channel encrypted & saved.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to configure messaging channel.",
      });
    },
  });

  const saveSsoMut = useMutation({
    mutationFn: () =>
      apiFetch("/integrations/sso/providers", {
        method: "POST",
        token,
        body: JSON.stringify({
          provider_type: ssoType,
          display_name: ssoName,
          issuer_url: ssoIssuer,
          authorization_endpoint: ssoAuthUrl,
          client_id: ssoClientId,
          client_secret: ssoClientSecret,
          allowed_domains: ssoDomainsCsv
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          enforce_sso_only: ssoEnforce,
          is_active: true,
        }),
      }),
    onSuccess: () => {
      setSsoClientSecret("");
      void queryClient.invalidateQueries({ queryKey: ["integrations", "sso"] });
      pushToast({
        tone: "success",
        title: "Enterprise SSO Identity Provider configured.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to save SSO provider.",
      });
    },
  });

  const downloadJvFile = async (fmt: "tally_xml" | "zoho_csv") => {
    if (!selectedRunId) return;
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    const res = await fetch(
      `${base}/integrations/accounting/payroll-runs/${selectedRunId}/journal-voucher/download?fmt=${fmt}`,
      { headers: { Authorization: `Bearer ${token ?? ""}` } },
    );
    if (!res.ok) {
      pushToast({ tone: "danger", title: "Journal Voucher export failed." });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download =
      fmt === "tally_xml" ? "payroll_jv_tally.xml" : "payroll_jv_zoho.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const downloadCustomReportCsv = async (id: string, name: string) => {
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    const res = await fetch(
      `${base}/integrations/custom-reports/${id}/export.csv`,
      {
        headers: { Authorization: `Bearer ${token ?? ""}` },
      },
    );
    if (!res.ok) {
      pushToast({ tone: "danger", title: "Custom report CSV export failed." });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name.toLowerCase().replace(/[^a-z0-9]+/g, "_")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const previewColumns: DataColumn<Record<string, unknown>>[] =
    React.useMemo(() => {
      if (!previewResult) return [];
      return previewResult.columns.map((col) => ({
        key: col,
        header: formatLabel(col),
        render: (r) => (
          <span className="tabular-nums">{String(r[col] ?? "—")}</span>
        ),
      }));
    }, [previewResult]);

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Integrations"
          description="Payroll sync, payouts, custom reports, webhooks, and SSO."
        />

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            ...(canCustomReports
              ? [
                  {
                    id: "custom-reports",
                    label: "Custom Report Builder",
                    count: customReportsQ.data?.length,
                  },
                ]
              : []),
            ...(canFinanceExport
              ? [{ id: "finance", label: "Tally / Zoho JV & Bank-API Payouts" }]
              : []),
            ...(canManageIntegrations
              ? [
                  { id: "developer", label: "REST API Keys & Webhooks" },
                  {
                    id: "channels-sso",
                    label: "SMS / WhatsApp & Enterprise SSO",
                  },
                ]
              : []),
          ]}
        />

        {/* TAB 1: CUSTOM REPORT BUILDER & SCHEDULED EMAIL REPORTS */}
        {tab === "custom-reports" && canCustomReports && (
          <div className="space-y-6">
            <div className="flex justify-end">
              <Button size="sm" onClick={() => setReportDrawerOpen(true)}>
                <Plus className="h-3.5 w-3.5" />
                <span>New Custom Report &amp; Schedule</span>
              </Button>
            </div>

            <Card className="divide-y divide-[var(--karya-border-default)]">
              {(customReportsQ.data ?? []).length === 0 ? (
                <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                  No custom report definitions saved yet. Create a custom column
                  projection and schedule weekly or monthly email delivery.
                </div>
              ) : (
                (customReportsQ.data ?? []).map((cr) => (
                  <div
                    key={cr.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-4"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-[16px] leading-6">
                          {cr.name}
                        </span>
                        <StatusBadge tone="info">
                          {cr.base_report_code}
                        </StatusBadge>
                        {cr.schedule_cadence && (
                          <StatusBadge tone="success">
                            {formatLabel(cr.schedule_cadence)}
                          </StatusBadge>
                        )}
                      </div>
                      <div className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                        Columns: {cr.selected_columns.join(", ")}
                        {cr.last_sent_at
                          ? ` • Last Emailed: ${new Date(cr.last_sent_at).toLocaleString()}`
                          : ""}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => runCustomReportMut.mutate(cr.id)}
                      >
                        <Play className="h-3.5 w-3.5" />
                        <span>Run Preview</span>
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          void downloadCustomReportCsv(cr.id, cr.name)
                        }
                      >
                        <FileDown className="h-3.5 w-3.5" />
                        <span>CSV</span>
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => sendScheduledMut.mutate(cr.id)}
                      >
                        <MailCheck className="h-3.5 w-3.5" />
                        <span>Send Email Now</span>
                      </Button>
                    </div>
                  </div>
                ))
              )}
            </Card>

            {previewResult && (
              <div className="space-y-2">
                <h3 className="text-[16px] leading-6 font-semibold">
                  Live Preview: {previewResult.name} ({previewResult.total_rows}{" "}
                  rows)
                </h3>
                <DataTable
                  columns={previewColumns}
                  rows={previewResult.rows}
                  rowKey={(r) => JSON.stringify(r)}
                  emptyTitle="No rows matched"
                  emptyDescription="The underlying report returned zero rows for your scope."
                />
              </div>
            )}
          </div>
        )}

        {/* TAB 2: TALLY PRIME / ZOHO BOOKS JV & RAZORPAYX / CASHFREE PAYOUTS */}
        {tab === "finance" && canFinanceExport && (
          <div className="space-y-6">
            <Card className="space-y-4 p-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-[16px] leading-6 font-semibold">
                    Double-Entry Payroll Journal Voucher (Tally Prime &amp; Zoho
                    Books)
                  </h2>
                  <p className="karya-caption text-[var(--karya-text-secondary)]">
                    Verifies Total Debits == Total Credits to ₹0.00 before
                    exporting XML/CSV.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    aria-label="Approved Payroll Run"
                    value={selectedRunId}
                    onChange={(e) => setSelectedRunId(e.target.value)}
                    className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                  >
                    <option value="">Select Approved/Finalized Run</option>
                    {(runsQ.data ?? [])
                      .filter(
                        (r) =>
                          !r.is_dry_run &&
                          (r.status === "approved_pre_disbursement" ||
                            r.status === "disbursed_finalized"),
                      )
                      .map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.pay_year}-{String(r.pay_month).padStart(2, "0")} (
                          {formatLabel(r.status)})
                        </option>
                      ))}
                  </select>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!selectedRunId}
                    onClick={() => void downloadJvFile("tally_xml")}
                  >
                    <FileSpreadsheet className="h-3.5 w-3.5" />
                    <span>Tally Prime XML</span>
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!selectedRunId}
                    onClick={() => void downloadJvFile("zoho_csv")}
                  >
                    <FileDown className="h-3.5 w-3.5" />
                    <span>Zoho Books CSV</span>
                  </Button>
                </div>
              </div>

              {jvQ.data && (
                <div className="space-y-3 border-t border-[var(--karya-border-default)] pt-4 text-[16px] leading-6">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono karya-caption">
                      {jvQ.data.voucher_number}
                    </span>
                    <div className="flex items-center gap-3 tabular-nums">
                      <span>Debits: ₹{jvQ.data.total_debits}</span>
                      <span>Credits: ₹{jvQ.data.total_credits}</span>
                      <StatusBadge
                        tone={jvQ.data.is_balanced ? "success" : "danger"}
                      >
                        {jvQ.data.is_balanced
                          ? "Balanced (₹0.00 diff)"
                          : "Unbalanced"}
                      </StatusBadge>
                    </div>
                  </div>
                  <div className="divide-y divide-[var(--karya-border-default)] rounded border border-[var(--karya-border-default)]">
                    {jvQ.data.lines.map((ln) => (
                      <div
                        key={`${ln.entry_side}-${ln.component_code}`}
                        className="flex items-center justify-between px-3 py-2 karya-caption"
                      >
                        <div>
                          <span className="font-medium">{ln.ledger_name}</span>{" "}
                          <span className="font-mono karya-caption text-[var(--karya-text-muted)]">
                            ({ln.component_code})
                          </span>
                        </div>
                        <span className="tabular-nums font-medium">
                          {ln.entry_side === "debit"
                            ? `Dr ₹${ln.amount}`
                            : `Cr ₹${ln.amount}`}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </Card>

            {canBankView && (
              <Card className="space-y-4 p-6">
                <h2 className="text-[16px] leading-6 font-semibold">
                  Direct Bank-API Salary Disbursal (RazorpayX / Cashfree)
                </h2>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="flex flex-col gap-2">
                    <label className="text-[16px] leading-6 font-medium">
                      Payout Rail
                    </label>
                    <select
                      value={payoutProvider}
                      onChange={(e) =>
                        setPayoutProvider(
                          e.target.value as "razorpayx" | "cashfree",
                        )
                      }
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                    >
                      <option value="razorpayx">RazorpayX Payouts API</option>
                      <option value="cashfree">Cashfree Payouts API</option>
                    </select>
                  </div>
                  <Input
                    label="Corporate Debit Account / Virtual Account"
                    value={sourceAcct}
                    onChange={(e) => setSourceAcct(e.target.value)}
                  />
                  <div className="flex items-end">
                    <Button
                      className="w-full"
                      disabled={!selectedRunId}
                      loading={directPayoutMut.isPending}
                      onClick={() => directPayoutMut.mutate()}
                    >
                      <Send className="h-3.5 w-3.5" />
                      <span>Generate API Disbursal Batch</span>
                    </Button>
                  </div>
                </div>
                {latestPayout && (
                  <div className="rounded bg-emerald-50/70 p-3 karya-caption text-emerald-950">
                    Batch <code>{latestPayout.disbursement_batch_id}</code>{" "}
                    generated for <strong>{latestPayout.total_items}</strong>{" "}
                    employees (₹
                    {latestPayout.total_amount_inr}) • Automatically excluded{" "}
                    <strong>{latestPayout.excluded_on_hold_count}</strong>{" "}
                    On-Hold salaries.
                  </div>
                )}
              </Card>
            )}

            <Card className="space-y-4 p-6">
              <h2 className="text-[16px] leading-6 font-semibold">
                Custom GL Account Mappings
              </h2>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
                <Input
                  label="Component Code"
                  value={compCode}
                  onChange={(e) => setCompCode(e.target.value)}
                />
                <Input
                  label="Tally / Zoho Ledger Name"
                  value={ledgerName}
                  onChange={(e) => setLedgerName(e.target.value)}
                />
                <Input
                  label="GL Code"
                  value={acctCode}
                  onChange={(e) => setAcctCode(e.target.value)}
                />
                <div className="flex flex-col gap-2">
                  <label className="text-[16px] leading-6 font-medium">
                    Side
                  </label>
                  <select
                    value={entrySide}
                    onChange={(e) =>
                      setEntrySide(e.target.value as "debit" | "credit")
                    }
                    className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                  >
                    <option value="debit">Debit (Expense)</option>
                    <option value="credit">Credit (Liability)</option>
                  </select>
                </div>
              </div>
              <Button
                size="sm"
                variant="outline"
                onClick={() => saveLedgerMut.mutate()}
              >
                Save GL Mapping ({(ledgersQ.data ?? []).length} configured)
              </Button>
            </Card>
          </div>
        )}

        {/* TAB 3: PUBLIC REST API KEYS & OUTBOUND HMAC WEBHOOKS */}
        {tab === "developer" && canManageIntegrations && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="space-y-4 p-6">
              <div className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-[var(--karya-brand)]" />
                <h2 className="text-[16px] leading-6 font-semibold">
                  Scoped Public REST API Keys
                </h2>
              </div>
              <Input
                label="Integration Name"
                value={keyName}
                onChange={(e) => setKeyName(e.target.value)}
              />
              <Input
                label="Scopes (Comma-separated)"
                value={keyScopesCsv}
                onChange={(e) => setKeyScopesCsv(e.target.value)}
                helperText="Allowed: employees:read, attendance:read, attendance:write, leave:read, reports:read, payroll:read"
              />
              <Button
                size="sm"
                loading={mintKeyMut.isPending}
                onClick={() => mintKeyMut.mutate()}
              >
                Mint Scoped API Key
              </Button>

              {mintedKeyOnce && (
                <div className="flex items-center justify-between gap-2 rounded border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] p-3 karya-caption text-[var(--karya-warning-fg)]">
                  <code className="break-all font-mono">{mintedKeyOnce}</code>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      void copyToClipboard(mintedKeyOnce);
                      pushToast({ tone: "info", title: "API key copied." });
                    }}
                  >
                    <Copy className="h-3.5 w-3.5" />
                  </Button>
                </div>
              )}

              <div className="divide-y divide-[var(--karya-border-default)] border-t border-[var(--karya-border-default)] pt-2">
                {(apiKeysQ.data ?? []).map((k) => (
                  <div
                    key={k.id}
                    className="flex items-center justify-between py-3 karya-caption"
                  >
                    <div>
                      <div className="font-medium">
                        {k.name} —{" "}
                        <code className="karya-caption">{k.key_prefix}...</code>
                      </div>
                      <div className="text-[var(--karya-text-secondary)]">
                        {k.scopes.join(", ")}
                      </div>
                    </div>
                    {k.revoked_at ? (
                      <StatusBadge tone="danger">Revoked</StatusBadge>
                    ) : (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => revokeKeyMut.mutate(k.id)}
                      >
                        <ShieldOff className="h-3.5 w-3.5" />
                        <span>Revoke</span>
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            </Card>

            <Card className="space-y-4 p-6">
              <div className="flex items-center gap-2">
                <Webhook className="h-4 w-4 text-[var(--karya-brand)]" />
                <h2 className="text-[16px] leading-6 font-semibold">
                  SSRF-Protected HTTPS Webhooks (HMAC-SHA256)
                </h2>
              </div>
              <Input
                label="Endpoint Description"
                value={whDesc}
                onChange={(e) => setWhDesc(e.target.value)}
              />
              <Input
                label="HTTPS Target URL"
                value={whUrl}
                onChange={(e) => setWhUrl(e.target.value)}
              />
              <Input
                label="Subscribed Events"
                value={whEventsCsv}
                onChange={(e) => setWhEventsCsv(e.target.value)}
              />
              <Button
                size="sm"
                loading={createWebhookMut.isPending}
                onClick={() => createWebhookMut.mutate()}
              >
                Register Webhook Endpoint
              </Button>

              {whSecretOnce && (
                <div className="rounded border border-emerald-300 bg-emerald-50/80 p-3 karya-caption text-emerald-950">
                  Signing Secret (copy once):{" "}
                  <code className="font-mono">{whSecretOnce}</code>
                </div>
              )}

              <div className="divide-y divide-[var(--karya-border-default)] border-t border-[var(--karya-border-default)] pt-2">
                {(webhooksQ.data ?? []).map((w) => (
                  <div
                    key={w.id}
                    className="flex items-center justify-between gap-2 py-3 karya-caption"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-medium">
                        {w.description}
                      </div>
                      <div className="truncate karya-caption text-[var(--karya-text-secondary)]">
                        {w.target_url}
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => testWebhookMut.mutate(w.id)}
                    >
                      Ping
                    </Button>
                  </div>
                ))}
              </div>
            </Card>
          </div>
        )}

        {/* TAB 4: SMS / WHATSAPP & ENTERPRISE SSO */}
        {tab === "channels-sso" && canManageIntegrations && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="space-y-4 p-6">
              <div className="flex items-center gap-2">
                <MessageCircle className="h-4 w-4 text-[var(--karya-brand)]" />
                <h2 className="text-[16px] leading-6 font-semibold">
                  SMS (Indian DLT) &amp; WhatsApp Business Alerts
                </h2>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-2">
                  <label className="text-[16px] leading-6 font-medium">
                    Channel
                  </label>
                  <select
                    value={msgChannel}
                    onChange={(e) =>
                      setMsgChannel(e.target.value as "sms" | "whatsapp")
                    }
                    className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                  >
                    <option value="whatsapp">WhatsApp Business</option>
                    <option value="sms">Indian DLT SMS</option>
                  </select>
                </div>
                <Input
                  label="Provider (META_CLOUD / MSG91 / GUPSHUP)"
                  value={msgProvider}
                  onChange={(e) => setMsgProvider(e.target.value)}
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Sender Phone / 6-Char Header"
                  value={msgSender}
                  onChange={(e) => setMsgSender(e.target.value)}
                />
                <Input
                  label="TRAI DLT Entity ID (SMS)"
                  value={msgDlt}
                  onChange={(e) => setMsgDlt(e.target.value)}
                />
              </div>
              <Input
                label="Provider API Token (KMS Envelope-Encrypted)"
                type="password"
                value={msgApiKey}
                onChange={(e) => setMsgApiKey(e.target.value)}
              />
              <Button
                size="sm"
                disabled={msgApiKey.trim().length < 8}
                loading={saveMessagingMut.isPending}
                onClick={() => saveMessagingMut.mutate()}
              >
                Save Messaging Channel ({(messagingQ.data ?? []).length} active)
              </Button>
            </Card>

            <Card className="space-y-4 p-6">
              <div className="flex items-center gap-2">
                <Lock className="h-4 w-4 text-[var(--karya-brand)]" />
                <h2 className="text-[16px] leading-6 font-semibold">
                  Enterprise SSO (Google OIDC / Microsoft Entra / SAML 2.0)
                </h2>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-2">
                  <label className="text-[16px] leading-6 font-medium">
                    Protocol
                  </label>
                  <select
                    value={ssoType}
                    onChange={(e) =>
                      setSsoType(
                        e.target.value as
                          | "oidc_google"
                          | "oidc_entra"
                          | "oidc_custom"
                          | "saml2",
                      )
                    }
                    className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                  >
                    <option value="oidc_google">Google Workspace (OIDC)</option>
                    <option value="oidc_entra">
                      Microsoft Entra ID (OIDC)
                    </option>
                    <option value="oidc_custom">Okta / Custom OIDC</option>
                    <option value="saml2">Enterprise SAML 2.0</option>
                  </select>
                </div>
                <Input
                  label="Display Name"
                  value={ssoName}
                  onChange={(e) => setSsoName(e.target.value)}
                />
              </div>
              <Input
                label="HTTPS Issuer URL"
                value={ssoIssuer}
                onChange={(e) => setSsoIssuer(e.target.value)}
              />
              <Input
                label="HTTPS Authorization Endpoint"
                value={ssoAuthUrl}
                onChange={(e) => setSsoAuthUrl(e.target.value)}
              />
              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Client ID"
                  value={ssoClientId}
                  onChange={(e) => setSsoClientId(e.target.value)}
                />
                <Input
                  label="Client Secret (Encrypted)"
                  type="password"
                  value={ssoClientSecret}
                  onChange={(e) => setSsoClientSecret(e.target.value)}
                />
              </div>
              <Input
                label="Allowed Corporate Email Domains"
                value={ssoDomainsCsv}
                onChange={(e) => setSsoDomainsCsv(e.target.value)}
              />
              <label className="flex items-center gap-2 text-[16px] leading-6">
                <input
                  type="checkbox"
                  checked={ssoEnforce}
                  onChange={(e) => setSsoEnforce(e.target.checked)}
                />
                <span>Enforce SSO-Only Login for these domains</span>
              </label>
              <Button
                size="sm"
                disabled={!ssoClientId || ssoClientSecret.trim().length < 8}
                loading={saveSsoMut.isPending}
                onClick={() => saveSsoMut.mutate()}
              >
                Save SSO Provider ({(ssoQ.data ?? []).length} configured)
              </Button>
            </Card>
          </div>
        )}
      </div>

      {/* DRAWER: NEW CUSTOM REPORT DEFINITION & SCHEDULE */}
      <Drawer
        open={reportDrawerOpen}
        onClose={() => setReportDrawerOpen(false)}
        title="Create Custom Report & Email Schedule"
        description="Projects selected columns from your RBAC-authorized datasets."
      >
        <div className="space-y-4">
          <Input
            label="Custom Report Name"
            required
            value={crName}
            onChange={(e) => setCrName(e.target.value)}
          />
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Base Dataset
            </label>
            <select
              value={crDataset}
              onChange={(e) => {
                const code = e.target.value;
                setCrDataset(code);
                if (DATASET_DEFAULT_COLUMNS[code]) {
                  setCrColsCsv(DATASET_DEFAULT_COLUMNS[code]);
                }
              }}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              {(catalogQ.data ?? []).map((c) => (
                <option key={c.code} value={c.code}>
                  {c.name} ({c.code})
                </option>
              ))}
            </select>
          </div>
          <Input
            label="Selected Columns (Comma-separated)"
            required
            value={crColsCsv}
            onChange={(e) => setCrColsCsv(e.target.value)}
          />
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Automated Email Schedule
            </label>
            <select
              value={crCadence}
              onChange={(e) => setCrCadence(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="">On-Demand Only (No Schedule)</option>
              <option value="daily_0800">Daily at 08:00 IST</option>
              <option value="weekly_monday_0800">
                Every Monday at 08:00 IST
              </option>
              <option value="monthly_1st_0800">
                1st of Every Month at 08:00 IST
              </option>
            </select>
          </div>
          <Input
            label="Recipient Emails (Comma-separated)"
            value={crEmailsCsv}
            onChange={(e) => setCrEmailsCsv(e.target.value)}
            placeholder="hr@company.com, leadership@company.com"
          />
          <Button
            className="w-full"
            loading={createCustomReportMut.isPending}
            disabled={!crName || !crColsCsv.trim()}
            onClick={() => createCustomReportMut.mutate()}
          >
            Save Custom Report
          </Button>
        </div>
      </Drawer>
    </AppShell>
  );
}
