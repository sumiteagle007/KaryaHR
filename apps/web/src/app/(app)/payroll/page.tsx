"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Eye,
  EyeOff,
  FlaskConical,
  Lock,
  Play,
  ShieldAlert,
  Unlock,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface PayGroupItem {
  id: string;
  legal_entity_id: string;
  name: string;
  pay_day_of_month: number;
  day_calc_basis: string;
}

interface StatutoryRule {
  pack_id: string;
  version_id: string;
  country_code: string;
  state_code: string | null;
  rule_type: string;
  name: string;
  version_no: number;
  effective_from: string;
  status: string;
  validated_by_ca: string | null;
}

interface PayrollRunItem {
  id: string;
  legal_entity_id: string;
  pay_group_id: string;
  pay_year: number;
  pay_month: number;
  is_dry_run: boolean;
  status: string;
  total_employees: number;
  held_employees: number;
  total_gross: string;
  total_deductions: string;
  total_employer_statutory: string;
  total_net: string;
  validation_summary: {
    blockers?: string[];
    warnings?: string[];
    blocker_count?: number;
    warning_count?: number;
  };
  unlock_reason: string | null;
  finalized_at: string | null;
}

interface PayrollLine {
  component_code: string;
  component_name: string;
  category: string;
  amount: string;
  taxable_amount: string;
  is_arrear: boolean;
}

interface PayrollMemberRow {
  id: string;
  payroll_run_id: string;
  employee_id: string;
  emp_code: string;
  emp_name: string;
  segment_start_date: string;
  segment_end_date: string;
  day_calc_basis: string;
  denominator_days: string;
  paid_days: string;
  lop_days: string;
  gross_pay: string;
  total_deductions: string;
  employer_statutory: string;
  net_pay: string;
  payout_status: string;
  hold_reason: string | null;
  payslip_password_hint: string | null;
  snapshot: Record<string, unknown>;
  lines: PayrollLine[];
}

interface ReconciliationData {
  payroll_run_id: string;
  prev_run_id: string | null;
  headcount_delta: number;
  gross_delta: string;
  net_delta: string;
  statutory_delta: string;
  employee_variances: Array<{
    emp_code: string;
    emp_name: string;
    tag: string;
    prev_gross: string;
    curr_gross: string;
    delta_gross: string;
    delta_pct: string;
  }>;
}

interface TaxDeclarationData {
  id: string;
  employee_id: string;
  financial_year: string;
  regime: "new" | "old";
  declared_jsonb: Record<string, string>;
  verified_jsonb: Record<string, string>;
  verification_status: string;
  projected_annual_tax: string;
  projected_monthly_tds: string;
}

const statusTone: Record<string, BadgeTone> = {
  draft: "neutral",
  pending_approval: "warning",
  approved_pre_disbursement: "info",
  disbursed_finalized: "success",
  ready: "success",
  on_hold: "warning",
  disbursed: "info",
};

function formatInr(val: string | number | undefined): string {
  const num = Number(val ?? 0);
  if (Number.isNaN(num)) return "₹0.00";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
}

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export default function PayrollPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const permSet = React.useMemo(() => new Set(me?.permissions ?? []), [me]);
  const flagSet = React.useMemo(() => new Set(me?.sensitive_flags ?? []), [me]);
  const canManagePayroll =
    permSet.has("payroll.run.view") && flagSet.has("payroll.run.view");
  const canCreateRun = permSet.has("payroll.run.create");
  const canEditRun = permSet.has("payroll.run.edit");
  const canApproveRun = permSet.has("payroll.run.approve");
  const canUnlockStage1 = permSet.has("payroll.pre_disburse_unlock");
  const canExportRun = permSet.has("payroll.run.export");

  const [topMode, setTopMode] = React.useState<"admin" | "ess">(
    canManagePayroll ? "admin" : "ess",
  );
  React.useEffect(() => {
    if (!canManagePayroll) setTopMode("ess");
  }, [canManagePayroll]);

  const [wizardStep, setWizardStep] = React.useState("review");
  const [selectedGroupId, setSelectedGroupId] = React.useState("");
  const [payYear, setPayYear] = React.useState("2026");
  const [payMonth, setPayMonth] = React.useState("12");
  const [isDryRunMode, setIsDryRunMode] = React.useState(false);
  const [selectedRunId, setSelectedRunId] = React.useState<string>("");
  const [activeItem, setActiveItem] = React.useState<PayrollMemberRow | null>(
    null,
  );

  // Stage-1 Owner MFA Unlock Drawer
  const [unlockOpen, setUnlockOpen] = React.useState(false);
  const [mfaCode, setMfaCode] = React.useState("");
  const [unlockReason, setUnlockReason] = React.useState("");
  const [bankFormat, setBankFormat] = React.useState("HDFC");

  // ESS state
  const [showEssAmounts, setShowEssAmounts] = React.useState(false);
  const [pdfPromptItem, setPdfPromptItem] =
    React.useState<PayrollMemberRow | null>(null);
  const [pdfPassword, setPdfPassword] = React.useState("");
  const [essRegime, setEssRegime] = React.useState<"new" | "old">("new");
  const [sec80C, setSec80C] = React.useState("0");
  const [sec80D, setSec80D] = React.useState("0");
  const [hraExempt, setHraExempt] = React.useState("0");

  const payGroupsQ = useQuery({
    queryKey: ["org", "pay-groups", me?.tenant_id],
    enabled: Boolean(token && canManagePayroll),
    queryFn: () => apiFetch<PayGroupItem[]>("/org/pay-groups", { token }),
  });

  React.useEffect(() => {
    if (!selectedGroupId && payGroupsQ.data && payGroupsQ.data.length > 0) {
      setSelectedGroupId(payGroupsQ.data[0].id);
    }
  }, [payGroupsQ.data, selectedGroupId]);

  const runsQ = useQuery({
    queryKey: ["payroll", "runs", me?.tenant_id],
    enabled: Boolean(token && canManagePayroll),
    queryFn: () => apiFetch<PayrollRunItem[]>("/payroll/runs", { token }),
  });

  React.useEffect(() => {
    if (!selectedRunId && runsQ.data && runsQ.data.length > 0) {
      setSelectedRunId(runsQ.data[0].id);
    }
  }, [runsQ.data, selectedRunId]);

  const activeRun = React.useMemo(
    () => runsQ.data?.find((r) => r.id === selectedRunId) ?? null,
    [runsQ.data, selectedRunId],
  );

  const runItemsQ = useQuery({
    queryKey: ["payroll", "items", selectedRunId],
    enabled: Boolean(token && canManagePayroll && selectedRunId),
    queryFn: () =>
      apiFetch<PayrollMemberRow[]>(`/payroll/runs/${selectedRunId}/items`, {
        token,
      }),
  });

  const reconQ = useQuery({
    queryKey: ["payroll", "reconciliation", selectedRunId],
    enabled: Boolean(token && canManagePayroll && selectedRunId),
    queryFn: () =>
      apiFetch<ReconciliationData>(
        `/payroll/runs/${selectedRunId}/reconciliation`,
        { token },
      ),
  });

  const rulesQ = useQuery({
    queryKey: ["payroll", "statutory-rules", me?.tenant_id],
    enabled: Boolean(token && canManagePayroll && wizardStep === "inputs"),
    queryFn: () =>
      apiFetch<StatutoryRule[]>("/payroll/statutory-rules", { token }),
  });

  const essPayslipsQ = useQuery({
    queryKey: ["payroll", "my-payslips", me?.tenant_id],
    enabled: Boolean(token && topMode === "ess"),
    queryFn: () =>
      apiFetch<PayrollMemberRow[]>("/payroll/my/payslips", { token }),
  });

  const essTaxQ = useQuery({
    queryKey: ["payroll", "my-tax", me?.tenant_id],
    enabled: Boolean(token && topMode === "ess"),
    queryFn: () =>
      apiFetch<TaxDeclarationData>(
        "/payroll/my/tax-declaration?financial_year=2026-27",
        { token },
      ),
  });

  React.useEffect(() => {
    if (essTaxQ.data) {
      setEssRegime(essTaxQ.data.regime);
      setSec80C(String(essTaxQ.data.declared_jsonb["80C"] ?? "0"));
      setSec80D(String(essTaxQ.data.declared_jsonb["80D"] ?? "0"));
      setHraExempt(String(essTaxQ.data.declared_jsonb["HRA_EXEMPT"] ?? "0"));
    }
  }, [essTaxQ.data]);

  const seedRulesMut = useMutation({
    mutationFn: () =>
      apiFetch<StatutoryRule[]>("/payroll/statutory-rules/seed-defaults", {
        method: "POST",
        token,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["payroll", "statutory-rules"],
      });
      pushToast({
        tone: "success",
        title: "India statutory rule packs seeded.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to seed statutory rules.",
      });
    },
  });

  const computeRunMut = useMutation({
    mutationFn: () => {
      const pg = payGroupsQ.data?.find((g) => g.id === selectedGroupId);
      if (!pg) throw new Error("Select a Pay Group first.");
      return apiFetch<PayrollRunItem>("/payroll/runs", {
        method: "POST",
        token,
        body: JSON.stringify({
          legal_entity_id: pg.legal_entity_id,
          pay_group_id: pg.id,
          pay_year: Number(payYear),
          pay_month: Number(payMonth),
          is_dry_run: isDryRunMode,
        }),
      });
    },
    onSuccess: (created) => {
      setSelectedRunId(created.id);
      void queryClient.invalidateQueries({ queryKey: ["payroll"] });
      pushToast({
        tone: "success",
        title: created.is_dry_run
          ? "Sandbox Dry-Run computed (zero side-effects)."
          : "Monthly payroll run computed.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof Error ? err.message : "Payroll computation failed.",
      });
    },
  });

  const toggleHoldMut = useMutation({
    mutationFn: (params: { itemId: string; onHold: boolean }) =>
      apiFetch<PayrollMemberRow>(`/payroll/items/${params.itemId}/hold`, {
        method: "POST",
        token,
        body: JSON.stringify({
          on_hold: params.onHold,
          reason: params.onHold
            ? "Held by Payroll Admin prior to NEFT export"
            : null,
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["payroll"] });
      pushToast({ tone: "info", title: "Payout hold status updated." });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Unable to update hold status.",
      });
    },
  });

  const transitionMut = useMutation({
    mutationFn: (action: "submit" | "approve-stage1" | "finalize-stage2") =>
      apiFetch<PayrollRunItem>(`/payroll/runs/${selectedRunId}/${action}`, {
        method: "POST",
        token,
        body:
          action === "finalize-stage2"
            ? JSON.stringify({ password_protect_pdfs: true })
            : undefined,
      }),
    onSuccess: (updated) => {
      void queryClient.invalidateQueries({ queryKey: ["payroll"] });
      pushToast({
        tone: "success",
        title: `Payroll transitioned to ${formatLabel(updated.status)}.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Transition blocked.",
      });
    },
  });

  const unlockStage1Mut = useMutation({
    mutationFn: () =>
      apiFetch<PayrollRunItem>(`/payroll/runs/${selectedRunId}/unlock-stage1`, {
        method: "POST",
        token,
        body: JSON.stringify({
          mfa_code: mfaCode,
          unlock_reason: unlockReason,
        }),
      }),
    onSuccess: () => {
      setUnlockOpen(false);
      setMfaCode("");
      setUnlockReason("");
      void queryClient.invalidateQueries({ queryKey: ["payroll"] });
      pushToast({
        tone: "warning",
        title: "Stage 1 unlocked & logged to immutable Audit Trail.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "MFA / Owner verification failed.",
      });
    },
  });

  const saveTaxMut = useMutation({
    mutationFn: (submitForVerification: boolean) =>
      apiFetch<TaxDeclarationData>("/payroll/my/tax-declaration", {
        method: "PUT",
        token,
        body: JSON.stringify({
          financial_year: "2026-27",
          regime: essRegime,
          declared_jsonb: {
            "80C": sec80C || "0",
            "80D": sec80D || "0",
            HRA_EXEMPT: hraExempt || "0",
          },
          proofs_s3_keys: [],
          submit_for_verification: submitForVerification,
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["payroll", "my-tax"] });
      pushToast({
        tone: "success",
        title: "Tax declaration & TDS projection updated.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Unable to update tax declaration.",
      });
    },
  });

  async function downloadTextExport(path: string, filename: string) {
    if (!token) return;
    const res = await fetch(`${API_BASE}${path}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) {
      let msg = `Export failed (${res.status})`;
      try {
        const errJson = (await res.json()) as { message?: string };
        if (errJson.message) msg = errJson.message;
      } catch {
        // ignore
      }
      pushToast({ tone: "danger", title: msg });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleDownloadPayslipPdf(
    item: PayrollMemberRow,
    password: string | null,
  ) {
    if (!token) return;
    const res = await fetch(`${API_BASE}/payroll/my/payslips/${item.id}/pdf`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ password }),
    });
    if (!res.ok) {
      let msg = "Failed to unlock payslip PDF.";
      try {
        const errJson = (await res.json()) as { message?: string };
        if (errJson.message) msg = errJson.message;
      } catch {
        // ignore
      }
      pushToast({ tone: "danger", title: msg });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `payslip_${item.emp_code}_${item.segment_start_date}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
    setPdfPromptItem(null);
    setPdfPassword("");
  }

  const itemColumns: DataColumn<PayrollMemberRow>[] = [
    {
      key: "emp_code",
      header: "Emp ID",
      sortable: true,
      sortValue: (r) => r.emp_code,
      render: (r) => (
        <span className="font-mono karya-caption font-medium">
          {r.emp_code}
        </span>
      ),
    },
    {
      key: "emp_name",
      header: "Employee",
      sortable: true,
      sortValue: (r) => r.emp_name,
      render: (r) => (
        <div>
          <div className="font-medium text-[var(--karya-text-primary)]">
            {r.emp_name}
          </div>
          <div className="karya-caption text-[var(--karya-text-muted)]">
            {r.segment_start_date} → {r.segment_end_date}
          </div>
        </div>
      ),
    },
    {
      key: "paid_days",
      header: "Paid / LOP",
      align: "right",
      render: (r) => (
        <span className="tabular-nums text-[16px] leading-6">
          {r.paid_days} /{" "}
          <span className="text-[var(--karya-text-muted)]">{r.lop_days}</span>
        </span>
      ),
    },
    {
      key: "gross_pay",
      header: "Gross Pay",
      align: "right",
      sortable: true,
      sortValue: (r) => Number(r.gross_pay),
      render: (r) => (
        <span className="tabular-nums font-medium">
          {formatInr(r.gross_pay)}
        </span>
      ),
    },
    {
      key: "total_deductions",
      header: "PF/ESI/PT/TDS",
      align: "right",
      render: (r) => (
        <span className="tabular-nums text-[var(--karya-text-secondary)]">
          {formatInr(r.total_deductions)}
        </span>
      ),
    },
    {
      key: "net_pay",
      header: "Net Pay",
      align: "right",
      sortable: true,
      sortValue: (r) => Number(r.net_pay),
      render: (r) => (
        <span className="tabular-nums font-semibold text-[var(--karya-text-primary)]">
          {formatInr(r.net_pay)}
        </span>
      ),
    },
    {
      key: "payout_status",
      header: "Payout",
      render: (r) => (
        <div
          className="flex items-center gap-2"
          onClick={(e) => e.stopPropagation()}
        >
          <StatusBadge tone={statusTone[r.payout_status] ?? "neutral"}>
            {formatLabel(r.payout_status)}
          </StatusBadge>
          {canEditRun && activeRun?.status !== "disbursed_finalized" && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                toggleHoldMut.mutate({
                  itemId: r.id,
                  onHold: r.payout_status !== "on_hold",
                })
              }
            >
              {r.payout_status === "on_hold" ? "Release" : "Hold"}
            </Button>
          )}
        </div>
      ),
    },
  ];

  const blockers = activeRun?.validation_summary.blockers ?? [];
  const warnings = activeRun?.validation_summary.warnings ?? [];

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <PageHeader
            title={topMode === "admin" ? "Payroll" : "My Payslips & Tax"}
            description={
              topMode === "admin"
                ? "Review, lock, and disburse payroll with statutory calculations."
                : "View finalized payslips, download protected PDFs, and manage your tax regime."
            }
          />
          {canManagePayroll && (
            <div className="inline-flex rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] p-0.5">
              <button
                type="button"
                onClick={() => setTopMode("admin")}
                className={`rounded-[var(--karya-radius-sm)] px-3 py-2 karya-caption font-medium ${
                  topMode === "admin"
                    ? "bg-[var(--karya-brand)] text-white"
                    : "text-[var(--karya-text-secondary)]"
                }`}
              >
                Payroll Run Console
              </button>
              <button
                type="button"
                onClick={() => setTopMode("ess")}
                className={`rounded-[var(--karya-radius-sm)] px-3 py-2 karya-caption font-medium ${
                  topMode === "ess"
                    ? "bg-[var(--karya-brand)] text-white"
                    : "text-[var(--karya-text-secondary)]"
                }`}
              >
                My Payslips & Tax
              </button>
            </div>
          )}
        </div>

        {topMode === "admin" && canManagePayroll ? (
          <>
            {activeRun?.is_dry_run && (
              <div
                role="status"
                className="flex items-center justify-between rounded-[var(--karya-radius-md)] border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] px-4 py-3 text-[16px] leading-6 text-[var(--karya-warning-fg)]"
              >
                <div className="flex items-center gap-3 font-medium">
                  <FlaskConical className="h-4 w-4 shrink-0 text-amber-700" />
                  <span>
                    SANDBOX DRY-RUN MODE — Watermarked preview only. Bank NEFT
                    exports, statutory locks, loan deductions, and employee
                    emails are strictly disabled.
                  </span>
                </div>
              </div>
            )}

            <Card className="p-4">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-5 md:items-end">
                <div className="flex flex-col gap-2">
                  <label className="text-[16px] leading-6 font-medium text-[var(--karya-text-primary)]">
                    Pay Group
                  </label>
                  <select
                    value={selectedGroupId}
                    onChange={(e) => setSelectedGroupId(e.target.value)}
                    className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                  >
                    {(payGroupsQ.data ?? []).map((pg) => (
                      <option key={pg.id} value={pg.id}>
                        {pg.name} ({formatLabel(pg.day_calc_basis)})
                      </option>
                    ))}
                  </select>
                </div>

                <Input
                  label="Pay Year"
                  type="number"
                  value={payYear}
                  onChange={(e) => setPayYear(e.target.value)}
                />
                <Input
                  label="Pay Month (1-12)"
                  type="number"
                  min={1}
                  max={12}
                  value={payMonth}
                  onChange={(e) => setPayMonth(e.target.value)}
                />

                <div className="flex flex-col gap-2">
                  <label className="text-[16px] leading-6 font-medium text-[var(--karya-text-primary)]">
                    Execution Mode
                  </label>
                  <button
                    type="button"
                    onClick={() => setIsDryRunMode((v) => !v)}
                    className={`flex h-10 items-center justify-center gap-2 rounded-[var(--karya-radius-sm)] border px-3 text-[16px] leading-6 font-medium ${
                      isDryRunMode
                        ? "border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] text-[var(--karya-warning-fg)]"
                        : "border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] text-[var(--karya-text-primary)]"
                    }`}
                  >
                    <FlaskConical className="h-4 w-4" />
                    <span>
                      {isDryRunMode ? "Sandbox Dry-Run" : "Live Payroll Run"}
                    </span>
                  </button>
                </div>

                {canCreateRun && (
                  <Button
                    loading={computeRunMut.isPending}
                    onClick={() => computeRunMut.mutate()}
                    className="h-10"
                  >
                    <Play className="h-4 w-4" />
                    <span>
                      {isDryRunMode
                        ? "Run Sandbox Preview"
                        : "Compute / Recompute"}
                    </span>
                  </Button>
                )}
              </div>

              {(runsQ.data ?? []).length > 0 && (
                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--karya-border-default)] pt-3">
                  <span className="karya-caption font-medium text-[var(--karya-text-secondary)]">
                    Recent Runs:
                  </span>
                  {(runsQ.data ?? []).slice(0, 6).map((r) => (
                    <button
                      key={r.id}
                      type="button"
                      onClick={() => setSelectedRunId(r.id)}
                      className={`inline-flex items-center gap-2 rounded-[var(--karya-radius-sm)] border px-3 py-1 karya-caption ${
                        r.id === selectedRunId
                          ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)] font-medium text-[var(--karya-brand)]"
                          : "border-[var(--karya-border-default)] text-[var(--karya-text-secondary)]"
                      }`}
                    >
                      <span className="tabular-nums">
                        {r.pay_year}-{String(r.pay_month).padStart(2, "0")}
                      </span>
                      {r.is_dry_run && (
                        <span className="rounded bg-[var(--karya-warning-bg)] px-1 karya-caption font-semibold text-[var(--karya-warning-fg)]">
                          DRY
                        </span>
                      )}
                      <StatusBadge tone={statusTone[r.status] ?? "neutral"}>
                        {formatLabel(r.status)}
                      </StatusBadge>
                    </button>
                  ))}
                </div>
              )}
            </Card>

            {activeRun && (
              <>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card className="p-4">
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      Processed Headcount
                    </div>
                    <div className="mt-1 tabular-nums karya-title font-semibold text-[var(--karya-text-primary)]">
                      {activeRun.total_employees}
                    </div>
                    <div className="mt-1 karya-caption text-[var(--karya-text-muted)]">
                      {activeRun.held_employees} On-Hold (excluded from NEFT)
                    </div>
                  </Card>
                  <Card className="p-4">
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      Total Gross
                    </div>
                    <div className="mt-1 tabular-nums karya-title font-semibold text-[var(--karya-text-primary)]">
                      {formatInr(activeRun.total_gross)}
                    </div>
                    <div className="mt-1 tabular-nums karya-caption text-[var(--karya-text-muted)]">
                      MoM Delta: {formatInr(reconQ.data?.gross_delta ?? "0")}
                    </div>
                  </Card>
                  <Card className="p-4">
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      Employer Statutory (PF/ESI/LWF)
                    </div>
                    <div className="mt-1 tabular-nums karya-title font-semibold text-[var(--karya-text-primary)]">
                      {formatInr(activeRun.total_employer_statutory)}
                    </div>
                    <div className="mt-1 tabular-nums karya-caption text-[var(--karya-text-muted)]">
                      Employee Ded: {formatInr(activeRun.total_deductions)}
                    </div>
                  </Card>
                  <Card className="p-4">
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      Net Disbursement
                    </div>
                    <div className="mt-1 tabular-nums karya-title font-semibold text-[var(--karya-brand)]">
                      {formatInr(activeRun.total_net)}
                    </div>
                    <div className="mt-1">
                      <StatusBadge
                        tone={statusTone[activeRun.status] ?? "neutral"}
                      >
                        {formatLabel(activeRun.status)}
                      </StatusBadge>
                    </div>
                  </Card>
                </div>

                <Tabs
                  activeId={wizardStep}
                  onChange={setWizardStep}
                  items={[
                    { id: "inputs", label: "1. Statutory & Inputs" },
                    {
                      id: "validate",
                      label: "2. Pre-Payroll Validation",
                      count: blockers.length + warnings.length,
                    },
                    {
                      id: "review",
                      label: "3. Review, Variance & Holds",
                      count: runItemsQ.data?.length ?? 0,
                    },
                    { id: "lock", label: "4. 2-Stage Lock & Exports" },
                  ]}
                />

                {wizardStep === "inputs" && (
                  <Card className="space-y-4 p-6">
                    <div className="flex items-center justify-between">
                      <div>
                        <h2 className="text-[16px] font-semibold text-[var(--karya-text-primary)]">
                          Effective-Dated India Statutory Rule Packs
                        </h2>
                        <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                          Zero hardcoded rates: EPF, ESI, State PT, State LWF,
                          TDS (Old/New + 87A Marginal Relief) & Gratuity.
                        </p>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={seedRulesMut.isPending}
                        onClick={() => seedRulesMut.mutate()}
                      >
                        Seed Baseline India Rule Packs
                      </Button>
                    </div>

                    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                      {(rulesQ.data ?? []).map((rule) => (
                        <div
                          key={rule.version_id}
                          className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-semibold text-[16px] leading-6 text-[var(--karya-text-primary)]">
                              {rule.rule_type}{" "}
                              {rule.state_code
                                ? `(${rule.state_code})`
                                : "(National)"}
                            </span>
                            <StatusBadge tone="success">
                              v{rule.version_no} Published
                            </StatusBadge>
                          </div>
                          <div className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                            Effective from {rule.effective_from}
                          </div>
                          <div className="mt-1 karya-caption text-[var(--karya-text-muted)]">
                            {rule.validated_by_ca ?? "CA Validated"}
                          </div>
                        </div>
                      ))}
                    </div>
                  </Card>
                )}

                {wizardStep === "validate" && (
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <Card className="p-6">
                      <div className="flex items-center gap-2 text-[16px] leading-6 font-semibold text-[var(--karya-danger-fg)]">
                        <ShieldAlert className="h-4 w-4" />
                        <span>Critical Blockers ({blockers.length})</span>
                      </div>
                      <p className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                        Must reach zero before submitting payroll to Finance
                        Checker.
                      </p>
                      <div className="mt-3 space-y-2">
                        {blockers.length === 0 ? (
                          <div className="flex items-center gap-2 text-[16px] leading-6 text-emerald-700">
                            <CheckCircle2 className="h-4 w-4" />
                            <span>All critical pre-payroll checks passed.</span>
                          </div>
                        ) : (
                          blockers.map((b) => (
                            <div
                              key={b}
                              className="rounded bg-red-50 px-3 py-2 font-mono karya-caption text-red-900"
                            >
                              {b}
                            </div>
                          ))
                        )}
                      </div>
                    </Card>

                    <Card className="p-6">
                      <div className="flex items-center gap-2 text-[16px] leading-6 font-semibold text-amber-700">
                        <AlertTriangle className="h-4 w-4" />
                        <span>Advisory Warnings ({warnings.length})</span>
                      </div>
                      <p className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                        Review missing UAN/PAN higher-TDS notices and &gt;15%
                        MoM variances.
                      </p>
                      <div className="mt-3 space-y-2">
                        {warnings.length === 0 ? (
                          <div className="text-[16px] leading-6 text-[var(--karya-text-muted)]">
                            No warnings flagged for this run.
                          </div>
                        ) : (
                          warnings.map((w) => (
                            <div
                              key={w}
                              className="rounded bg-[var(--karya-warning-bg)] px-3 py-2 font-mono karya-caption text-[var(--karya-warning-fg)]"
                            >
                              {w}
                            </div>
                          ))
                        )}
                      </div>
                    </Card>
                  </div>
                )}

                {wizardStep === "review" && (
                  <DataTable
                    columns={itemColumns}
                    rows={runItemsQ.data ?? []}
                    rowKey={(r) => r.id}
                    isLoading={runItemsQ.isLoading}
                    onRowClick={(row) => setActiveItem(row)}
                    emptyTitle="No employees computed in this run"
                    emptyDescription="Ensure active employees with compensation records are mapped to this Pay Group."
                  />
                )}

                {wizardStep === "lock" && (
                  <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                    <Card className="space-y-4 p-6">
                      <h2 className="text-[16px] font-semibold text-[var(--karya-text-primary)]">
                        2-Stage Maker-Checker Lock Governance
                      </h2>
                      <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                        Stage 1 locks figures for Bank NEFT & ECR generation
                        (unlockable only by Company Owner + live TOTP MFA).
                        Stage 2 permanently finalizes disbursement, settles loan
                        EMIs, and publishes AES-encrypted PDF payslips.
                      </p>

                      <div className="flex flex-wrap gap-3 pt-2">
                        {canEditRun && activeRun.status === "draft" && (
                          <Button
                            disabled={
                              activeRun.is_dry_run || blockers.length > 0
                            }
                            loading={transitionMut.isPending}
                            onClick={() => transitionMut.mutate("submit")}
                          >
                            Submit to Finance Checker
                          </Button>
                        )}
                        {canApproveRun &&
                          activeRun.status === "pending_approval" && (
                            <Button
                              loading={transitionMut.isPending}
                              onClick={() =>
                                transitionMut.mutate("approve-stage1")
                              }
                            >
                              <Lock className="h-4 w-4" />
                              <span>Approve Stage 1 (Pre-Disbursement)</span>
                            </Button>
                          )}
                        {canUnlockStage1 &&
                          activeRun.status === "approved_pre_disbursement" && (
                            <Button
                              variant="outline"
                              onClick={() => setUnlockOpen(true)}
                            >
                              <Unlock className="h-4 w-4" />
                              <span>Owner + MFA Unlock Stage 1</span>
                            </Button>
                          )}
                        {canApproveRun &&
                          activeRun.status === "approved_pre_disbursement" && (
                            <Button
                              loading={transitionMut.isPending}
                              onClick={() =>
                                transitionMut.mutate("finalize-stage2")
                              }
                            >
                              <CheckCircle2 className="h-4 w-4" />
                              <span>
                                Finalize Stage 2 (Immutable & Publish PDFs)
                              </span>
                            </Button>
                          )}
                      </div>
                    </Card>

                    <Card className="space-y-4 p-6">
                      <h2 className="text-[16px] font-semibold text-[var(--karya-text-primary)]">
                        Disbursement & Statutory Return Files
                      </h2>
                      <div className="flex items-end gap-2">
                        <div className="flex-1">
                          <label className="karya-caption font-medium text-[var(--karya-text-secondary)]">
                            Bank NEFT Format (Excludes On-Hold Rows)
                          </label>
                          <select
                            value={bankFormat}
                            onChange={(e) => setBankFormat(e.target.value)}
                            className="mt-1 h-10 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                          >
                            <option value="HDFC">HDFC Corporate NEFT</option>
                            <option value="ICICI">ICICI CIB NEFT</option>
                            <option value="SBI">SBI Corporate Payout</option>
                            <option value="AXIS">Axis Corporate NEFT</option>
                            <option value="KOTAK">Kotak CMS NEFT</option>
                            <option value="GENERIC_NEFT">
                              Standard Generic NEFT
                            </option>
                          </select>
                        </div>
                        {canExportRun && (
                          <Button
                            variant="secondary"
                            disabled={
                              activeRun.is_dry_run ||
                              ![
                                "approved_pre_disbursement",
                                "disbursed_finalized",
                              ].includes(activeRun.status)
                            }
                            onClick={() =>
                              void downloadTextExport(
                                `/payroll/runs/${activeRun.id}/exports/bank-neft?bank_format=${bankFormat}`,
                                `neft_${bankFormat}_${activeRun.pay_year}_${activeRun.pay_month}.csv`,
                              )
                            }
                          >
                            <Download className="h-4 w-4" />
                            <span>NEFT CSV</span>
                          </Button>
                        )}
                      </div>

                      {canExportRun && (
                        <div className="flex flex-wrap gap-2 border-t border-[var(--karya-border-default)] pt-3">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              void downloadTextExport(
                                `/payroll/runs/${activeRun.id}/exports/epf-ecr`,
                                `epf_ecr_${activeRun.pay_year}_${activeRun.pay_month}.txt`,
                              )
                            }
                          >
                            EPF ECR (#~#)
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              void downloadTextExport(
                                `/payroll/runs/${activeRun.id}/exports/esi`,
                                `esi_${activeRun.pay_year}_${activeRun.pay_month}.csv`,
                              )
                            }
                          >
                            ESI Upload CSV
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              void downloadTextExport(
                                `/payroll/runs/${activeRun.id}/exports/pt-lwf`,
                                `pt_lwf_${activeRun.pay_year}_${activeRun.pay_month}.csv`,
                              )
                            }
                          >
                            State PT & LWF Summary
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              void downloadTextExport(
                                `/payroll/filings/form-24q?legal_entity_id=${activeRun.legal_entity_id}&financial_year=2026-27&quarter=Q3`,
                                `form24q_Q3_2026_27.json`,
                              )
                            }
                          >
                            Form 24Q (Quarterly)
                          </Button>
                        </div>
                      )}
                    </Card>
                  </div>
                )}
              </>
            )}
          </>
        ) : (
          /* Employee Self-Service (ESS) Payslips & Tax Portal */
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="space-y-4 p-6">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-[16px] font-semibold text-[var(--karya-text-primary)]">
                    My Published Payslips
                  </h2>
                  <p className="karya-caption text-[var(--karya-text-secondary)]">
                    AES-256 encrypted PDF payslips unlocked with your personal
                    formula password.
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setShowEssAmounts((v) => !v)}
                >
                  {showEssAmounts ? (
                    <EyeOff className="h-4 w-4" />
                  ) : (
                    <Eye className="h-4 w-4" />
                  )}
                  <span>{showEssAmounts ? "Hide Pay" : "Show Pay"}</span>
                </Button>
              </div>

              <div className="flex items-center justify-between rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] px-3 py-2 karya-caption">
                <span>Annual Tax Certificate (FY 2026-27)</span>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() =>
                    void downloadTextExport(
                      "/payroll/my/form-16/pdf?financial_year=2026-27",
                      "Form16_PartB_2026-27.pdf",
                    )
                  }
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Form 16 Part B PDF</span>
                </Button>
              </div>

              <div className="space-y-2.5">
                {(essPayslipsQ.data ?? []).length === 0 ? (
                  <p className="py-6 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                    No finalized payslips published yet.
                  </p>
                ) : (
                  (essPayslipsQ.data ?? []).map((ps) => (
                    <div
                      key={ps.id}
                      className="flex items-center justify-between rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3"
                    >
                      <div>
                        <div className="font-medium text-[16px] leading-6 text-[var(--karya-text-primary)]">
                          {ps.segment_start_date} → {ps.segment_end_date}
                        </div>
                        <div className="tabular-nums karya-caption text-[var(--karya-text-secondary)]">
                          Net Pay:{" "}
                          {showEssAmounts ? formatInr(ps.net_pay) : "₹ ••••••"}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setActiveItem(ps)}
                        >
                          Breakdown
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            if (ps.payslip_password_hint) {
                              setPdfPromptItem(ps);
                            } else {
                              void handleDownloadPayslipPdf(ps, null);
                            }
                          }}
                        >
                          <Download className="h-3.5 w-3.5" />
                          <span>PDF</span>
                        </Button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </Card>

            <Card className="space-y-4 p-6">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-[16px] font-semibold text-[var(--karya-text-primary)]">
                    Tax Regime & Investment Declaration (FY 2026-27)
                  </h2>
                  <p className="karya-caption text-[var(--karya-text-secondary)]">
                    Compare Old vs. New Regime and preview live monthly TDS
                    impact.
                  </p>
                </div>
                <StatusBadge tone="info">
                  {formatLabel(essTaxQ.data?.verification_status ?? "draft")}
                </StatusBadge>
              </div>

              <div className="grid grid-cols-2 gap-3 rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] p-3">
                <div>
                  <div className="karya-caption text-[var(--karya-text-secondary)]">
                    Projected Annual Tax
                  </div>
                  <div className="tabular-nums karya-title font-semibold text-[var(--karya-text-primary)]">
                    {formatInr(essTaxQ.data?.projected_annual_tax ?? "0")}
                  </div>
                </div>
                <div>
                  <div className="karya-caption text-[var(--karya-text-secondary)]">
                    Projected Monthly TDS
                  </div>
                  <div className="tabular-nums karya-title font-semibold text-[var(--karya-brand)]">
                    {formatInr(essTaxQ.data?.projected_monthly_tds ?? "0")}
                  </div>
                </div>
              </div>

              <div className="flex flex-col gap-2">
                <label className="text-[16px] leading-6 font-medium text-[var(--karya-text-primary)]">
                  Selected Income Tax Regime
                </label>
                <select
                  value={essRegime}
                  onChange={(e) =>
                    setEssRegime(e.target.value as "new" | "old")
                  }
                  className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                >
                  <option value="new">
                    New Tax Regime (Sec 115BAC — Default)
                  </option>
                  <option value="old">
                    Old Tax Regime (With 80C / 80D / HRA Exemptions)
                  </option>
                </select>
              </div>

              {essRegime === "old" && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <Input
                    label="Sec 80C (Max ₹1.5L)"
                    type="number"
                    value={sec80C}
                    onChange={(e) => setSec80C(e.target.value)}
                  />
                  <Input
                    label="Sec 80D Medical"
                    type="number"
                    value={sec80D}
                    onChange={(e) => setSec80D(e.target.value)}
                  />
                  <Input
                    label="HRA Exemption"
                    type="number"
                    value={hraExempt}
                    onChange={(e) => setHraExempt(e.target.value)}
                  />
                </div>
              )}

              <div className="flex flex-col gap-3 pt-2 sm:flex-row">
                <Button
                  variant="secondary"
                  loading={saveTaxMut.isPending}
                  onClick={() => saveTaxMut.mutate(false)}
                  className="w-full sm:w-auto"
                >
                  Save Draft & Recalculate TDS
                </Button>
                <Button
                  loading={saveTaxMut.isPending}
                  onClick={() => saveTaxMut.mutate(true)}
                  className="w-full sm:w-auto"
                >
                  Submit ITD to Finance
                </Button>
              </div>
            </Card>
          </div>
        )}
      </div>

      {/* Payslip Itemized Breakdown Drawer */}
      <Drawer
        open={Boolean(activeItem)}
        onClose={() => setActiveItem(null)}
        title={
          activeItem
            ? `${activeItem.emp_name} (${activeItem.emp_code})`
            : "Payslip Breakdown"
        }
        description={
          activeItem
            ? `Segment ${activeItem.segment_start_date} to ${activeItem.segment_end_date} • Paid ${activeItem.paid_days}/${activeItem.denominator_days} days`
            : undefined
        }
        width="lg"
      >
        {activeItem && (
          <div className="space-y-4">
            {Boolean(activeItem.snapshot.watermark) && (
              <div className="rounded border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] px-3 py-2 karya-caption font-semibold text-[var(--karya-warning-fg)]">
                {String(activeItem.snapshot.watermark)}
              </div>
            )}
            <div className="space-y-2">
              {activeItem.lines.map((ln, idx) => (
                <div
                  key={`${ln.component_code}-${idx}`}
                  className="flex items-center justify-between border-b border-[var(--karya-border-default)] py-2 text-[16px] leading-6"
                >
                  <div>
                    <span className="font-medium text-[var(--karya-text-primary)]">
                      {ln.component_name}
                    </span>
                    <span className="ml-2 rounded bg-[var(--karya-bg-subtle)] px-2 py-0.5 karya-caption text-[var(--karya-text-secondary)]">
                      {formatLabel(ln.category)}
                    </span>
                  </div>
                  <span className="tabular-nums font-medium">
                    {formatInr(ln.amount)}
                  </span>
                </div>
              ))}
            </div>
            <div className="rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] p-3.5">
              <div className="flex justify-between text-[16px] leading-6">
                <span>Gross Earnings</span>
                <span className="tabular-nums font-medium">
                  {formatInr(activeItem.gross_pay)}
                </span>
              </div>
              <div className="mt-1 flex justify-between text-[16px] leading-6">
                <span>Employee Deductions & Statutory</span>
                <span className="tabular-nums font-medium">
                  -{formatInr(activeItem.total_deductions)}
                </span>
              </div>
              <div className="mt-2 flex justify-between border-t border-[var(--karya-border-default)] pt-2 text-[16px] leading-6 font-semibold">
                <span>Net Take-Home Pay</span>
                <span className="tabular-nums text-[var(--karya-brand)]">
                  {formatInr(activeItem.net_pay)}
                </span>
              </div>
            </div>
          </div>
        )}
      </Drawer>

      {/* Stage-1 Owner + TOTP MFA Unlock Drawer */}
      <Drawer
        open={unlockOpen}
        onClose={() => setUnlockOpen(false)}
        title="Unlock Stage 1 Payroll (Company Owner + MFA)"
        description="Reverts Stage 1 (Pre-Disbursement) to Draft and writes an immutable security audit entry."
      >
        <div className="space-y-4">
          <Input
            label="6-Digit Authenticator TOTP Code"
            required
            maxLength={6}
            placeholder="123456"
            value={mfaCode}
            onChange={(e) => setMfaCode(e.target.value)}
          />
          <Input
            label="Mandatory Audit Reason (Min 10 chars)"
            required
            placeholder="e.g. Correcting December overtime input for Bengaluru branch"
            value={unlockReason}
            onChange={(e) => setUnlockReason(e.target.value)}
          />
          <Button
            variant="destructive"
            loading={unlockStage1Mut.isPending}
            onClick={() => unlockStage1Mut.mutate()}
          >
            Verify MFA & Unlock to Draft
          </Button>
        </div>
      </Drawer>

      {/* Password-Protected Payslip PDF Download Drawer */}
      <Drawer
        open={Boolean(pdfPromptItem)}
        onClose={() => {
          setPdfPromptItem(null);
          setPdfPassword("");
        }}
        title="Unlock Encrypted Payslip PDF"
        description={pdfPromptItem?.payslip_password_hint ?? undefined}
      >
        {pdfPromptItem && (
          <div className="space-y-4">
            <Input
              label="Payslip Password"
              type="password"
              required
              placeholder="e.g. ABCD1508"
              value={pdfPassword}
              onChange={(e) => setPdfPassword(e.target.value)}
              helperText={pdfPromptItem.payslip_password_hint ?? undefined}
            />
            <Button
              onClick={() =>
                void handleDownloadPayslipPdf(pdfPromptItem, pdfPassword)
              }
            >
              Decrypt & Download PDF
            </Button>
          </div>
        )}
      </Drawer>
    </AppShell>
  );
}
