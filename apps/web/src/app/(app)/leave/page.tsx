"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Clock, Pencil, Plus } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { ProgressRing } from "@/components/ui/progress-ring";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface LeaveBalance {
  leave_type_id: string;
  leave_code: string;
  leave_name: string;
  opening: string;
  accrued: string;
  available: string;
  used: string;
  pending: string;
}

interface LeaveTypeItem {
  id: string;
  code: string;
  name: string;
  is_paid: boolean;
}

interface LedgerEntry {
  id: string;
  entry_type: string;
  delta_days: string;
  reason: string;
  created_at: string;
}

interface LeaveReqItem {
  id: string;
  leave_type_id: string;
  start_date: string;
  end_date: string;
  is_half_day: boolean;
  chargeable_days: string;
  sandwich_days: string;
  status: string;
  reason: string;
}

interface LeavePreview {
  chargeable_days: string;
  sandwich_days: string;
  month_split: Record<string, string>;
  attachment_required: boolean;
  available_balance: string;
  sufficient_balance: boolean;
}

interface EmployeeContact {
  phone: string | null;
}

const leaveTone: Record<string, BadgeTone> = {
  approved: "success",
  pending: "warning",
  rejected: "danger",
  cancelled: "neutral",
};

const selectClass =
  "h-12 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-3 text-[16px] leading-6 text-[var(--karya-text-primary)] md:h-10";

type LeaveTab = "summary" | "request" | "history";

export default function LeavePage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [ledgerType, setLedgerType] = React.useState<LeaveBalance | null>(null);
  const [leaveView, setLeaveView] = React.useState<LeaveTab>("summary");
  const [dayMode, setDayMode] = React.useState<"full" | "half">("full");

  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("apply") === "1") setLeaveView("request");
    const view = params.get("view");
    if (view === "summary" || view === "history" || view === "request") {
      setLeaveView(view);
    }
  }, []);

  const [leaveTypeId, setLeaveTypeId] = React.useState("");
  const [startDate, setStartDate] = React.useState("");
  const [endDate, setEndDate] = React.useState("");
  const [startSession, setStartSession] = React.useState("FULL");
  const [endSession, setEndSession] = React.useState("FULL");
  const [reason, setReason] = React.useState("");
  const [preview, setPreview] = React.useState<LeavePreview | null>(null);

  const balancesQ = useQuery({
    queryKey: ["leave", "balances", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<LeaveBalance[]>("/leave/balances", { token }),
  });

  const typesQ = useQuery({
    queryKey: ["leave", "types", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<LeaveTypeItem[]>("/leave/types", { token }),
  });

  const requestsQ = useQuery({
    queryKey: ["leave", "requests", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<LeaveReqItem[]>("/leave/requests", { token }),
  });

  const contactQ = useQuery({
    queryKey: ["employees", "self", me?.employee_id],
    enabled: Boolean(token && me?.employee_id),
    queryFn: () =>
      apiFetch<EmployeeContact>(`/employees/${me?.employee_id}`, { token }),
    retry: false,
  });

  const ledgerQ = useQuery({
    queryKey: ["leave", "ledger", ledgerType?.leave_type_id],
    enabled: Boolean(token && ledgerType),
    queryFn: () =>
      apiFetch<LedgerEntry[]>(`/leave/ledger/${ledgerType?.leave_type_id}`, {
        token,
      }),
  });

  React.useEffect(() => {
    if (!token || !leaveTypeId || !startDate || !endDate) {
      setPreview(null);
      return;
    }
    void apiFetch<LeavePreview>("/leave/preview", {
      method: "POST",
      token,
      body: JSON.stringify({
        leave_type_id: leaveTypeId,
        start_date: startDate,
        end_date: endDate,
        is_half_day: startSession !== "FULL" || endSession !== "FULL",
        start_session: startSession,
        end_session: startDate === endDate ? startSession : endSession,
      }),
    })
      .then(setPreview)
      .catch(() => setPreview(null));
  }, [token, leaveTypeId, startDate, endDate, startSession, endSession]);

  const applyMutation = useMutation({
    mutationFn: () =>
      apiFetch("/leave/requests", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          leave_type_id: leaveTypeId,
          start_date: startDate,
          end_date: endDate,
          is_half_day: startSession !== "FULL" || endSession !== "FULL",
          start_session: startSession,
          end_session: startDate === endDate ? startSession : endSession,
          reason,
        }),
      }),
    onSuccess: () => {
      setReason("");
      setLeaveView("history");
      void queryClient.invalidateQueries({ queryKey: ["leave"] });
      pushToast({ tone: "success", title: "Leave request submitted" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Leave application failed",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/leave/requests/${id}/cancel`, { method: "POST", token }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["leave"] });
      pushToast({
        tone: "success",
        title: "Leave cancelled & balance restored",
      });
    },
  });

  const balances = balancesQ.data ?? [];
  const typesById = new Map((typesQ.data ?? []).map((type) => [type.id, type]));
  const remaining = balances.reduce((sum, row) => sum + Number(row.available), 0);
  const taken = balances.reduce((sum, row) => sum + Number(row.used), 0);
  const pendingDays = balances.reduce((sum, row) => sum + Number(row.pending), 0);
  const totalEntitlement = balances.reduce((sum, row) => {
    const entitlement = Number(row.opening) + Number(row.accrued);
    return sum + (entitlement > 0 ? entitlement : Number(row.used) + Number(row.available));
  }, 0);
  const usedPercent =
    totalEntitlement === 0
      ? 0
      : Math.round((taken / totalEntitlement) * 1000) / 10;
  const applied = pendingDays;
  const lwpBalance = balances.find((row) => {
    const type = typesById.get(row.leave_type_id);
    return row.leave_code === "LWP" || type?.is_paid === false;
  });
  const lwpTaken = Number(lwpBalance?.used ?? 0);
  const contactPhone = contactQ.data?.phone?.trim() || null;

  const setFullOrHalf = (mode: "full" | "half") => {
    setDayMode(mode);
    if (mode === "full") {
      setStartSession("FULL");
      setEndSession("FULL");
    } else {
      setStartSession("FIRST_HALF");
      setEndSession("FIRST_HALF");
      if (startDate) setEndDate(startDate);
    }
  };

  const cols: DataColumn<LeaveReqItem>[] = [
    {
      key: "type",
      header: "Type",
      render: (r) =>
        balances.find((b) => b.leave_type_id === r.leave_type_id)?.leave_name ??
        "Leave",
    },
    {
      key: "dates",
      header: "Dates",
      render: (r) => `${r.start_date} → ${r.end_date}`,
    },
    {
      key: "days",
      header: "Chargeable (Sandwich)",
      align: "right",
      render: (r) => `${r.chargeable_days}d (${r.sandwich_days}d)`,
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={leaveTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
    {
      key: "action",
      header: "Action",
      align: "right",
      render: (r) =>
        r.status === "pending" || r.status === "approved" ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => cancelMutation.mutate(r.id)}
          >
            Cancel
          </Button>
        ) : null,
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Leave"
          description="Summary, request, and history for your leave balances."
          actions={
            leaveView !== "request" ? (
              <Button onClick={() => setLeaveView("request")}>
                <Plus className="h-4 w-4" aria-hidden="true" />
                Apply Leave
              </Button>
            ) : undefined
          }
        />

        <div
          role="tablist"
          className="grid grid-cols-3 gap-2 rounded-[var(--karya-radius-md)] bg-[var(--karya-bg-subtle)] p-1"
        >
          {(
            [
              ["summary", "Summary", CalendarDays],
              ["request", "Request", Pencil],
              ["history", "History", Clock],
            ] as const
          ).map(([id, label, Icon]) => {
            const active = leaveView === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setLeaveView(id)}
                className={`inline-flex min-h-12 items-center justify-center gap-2 rounded-[var(--karya-radius-sm)] px-3 text-[16px] leading-6 font-medium md:min-h-10 ${
                  active
                    ? "bg-[var(--karya-brand-solid)] text-white"
                    : "text-[var(--karya-text-secondary)]"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                {label}
              </button>
            );
          })}
        </div>

        {leaveView === "summary" && (
          <>
            <Card>
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h2 className="karya-section-title text-[var(--karya-text-primary)]">
                    Leave Overview
                  </h2>
                  <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    Balance across all leave types
                  </p>
                </div>
                <span className="karya-caption rounded-full bg-[var(--karya-brand-soft)] px-3 py-1 tabular-nums text-[var(--karya-brand)]">
                  {balances.length} Types
                </span>
              </div>
              <div className="mt-6 flex flex-wrap items-center justify-between gap-6">
                <div>
                  <p className="karya-caption text-[var(--karya-text-muted)]">
                    Remaining
                  </p>
                  <p className="karya-kpi-value mt-2 text-[var(--karya-text-primary)]">
                    {remaining.toFixed(2)}{" "}
                    <span className="text-[16px] leading-6 font-medium text-[var(--karya-text-secondary)]">
                      days
                    </span>
                  </p>
                  <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    out of {totalEntitlement.toFixed(2)} total
                  </p>
                </div>
                <ProgressRing value={usedPercent} label="used" />
              </div>
              <div className="mt-6 grid grid-cols-3 gap-2 sm:gap-3">
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] p-4">
                  <p className="karya-caption text-[var(--karya-warning-fg)]">
                    Applied
                  </p>
                  <p className="mt-2 text-[20px] leading-7 font-semibold tabular-nums text-[var(--karya-warning-fg)]">
                    {applied.toFixed(1)}
                  </p>
                </div>
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-success-border)] bg-[var(--karya-success-bg)] p-4">
                  <p className="karya-caption text-[var(--karya-success-fg)]">
                    Taken
                  </p>
                  <p className="mt-2 text-[20px] leading-7 font-semibold tabular-nums text-[var(--karya-success-fg)]">
                    {taken.toFixed(1)}
                  </p>
                </div>
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-danger-border)] bg-[var(--karya-danger-bg)] p-4">
                  <p className="karya-caption text-[var(--karya-danger-fg)]">
                    LWP
                  </p>
                  <p className="mt-2 text-[20px] leading-7 font-semibold tabular-nums text-[var(--karya-danger-fg)]">
                    {lwpTaken.toFixed(1)}
                  </p>
                </div>
              </div>
            </Card>

            <div className="flex items-center justify-between gap-3">
              <h2 className="karya-section-title text-[var(--karya-text-primary)]">
                Leave Types
              </h2>
              <span className="karya-caption rounded-full bg-[var(--karya-brand-soft)] px-3 py-1 tabular-nums text-[var(--karya-brand)]">
                {balances.length} types
              </span>
            </div>

            <div className="space-y-4">
              {balances.map((b) => {
                const entitlement =
                  Number(b.opening) + Number(b.accrued) ||
                  Number(b.used) + Number(b.available);
                const usedPct =
                  entitlement === 0
                    ? 0
                    : Math.round((Number(b.used) / entitlement) * 1000) / 10;
                const type = typesById.get(b.leave_type_id);
                const typeLwp =
                  b.leave_code === "LWP" || type?.is_paid === false
                    ? Number(b.used)
                    : 0;
                return (
                  <button
                    key={b.leave_type_id}
                    type="button"
                    onClick={() => setLedgerType(b)}
                    className="karya-glass-1 w-full rounded-[var(--karya-radius-md)] p-4 text-left transition-[border-color,background-color] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:border-[var(--karya-glass-1-border-hover)]"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-3">
                        <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-solid)] font-mono text-[16px] leading-6 font-semibold text-white">
                          {b.leave_code}
                        </span>
                        <div className="min-w-0">
                          <p className="text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
                            {b.leave_name}
                          </p>
                          <p className="karya-caption text-[var(--karya-text-muted)]">
                            Total entitlement {entitlement.toFixed(2)} days
                          </p>
                        </div>
                      </div>
                      <span className="karya-caption shrink-0 rounded-full bg-[var(--karya-warning-bg)] px-3 py-1 tabular-nums text-[var(--karya-warning-fg)]">
                        {Number(b.available).toFixed(2)} left
                      </span>
                    </div>
                    <div className="mt-4 flex items-center justify-between gap-3 karya-caption text-[var(--karya-text-muted)]">
                      <span>{usedPct}% used</span>
                      <span className="tabular-nums">
                        {Number(b.used).toFixed(1)} of {entitlement.toFixed(2)}{" "}
                        taken
                      </span>
                    </div>
                    <div className="mt-2 h-2 overflow-hidden rounded-full bg-[var(--karya-bg-subtle)]">
                      <div
                        className="h-full rounded-full bg-[var(--karya-brand)]"
                        style={{ width: `${Math.min(100, usedPct)}%` }}
                      />
                    </div>
                    <div className="mt-4 grid grid-cols-3 gap-2 rounded-[var(--karya-radius-md)] bg-[var(--karya-bg-subtle)] p-3 text-center">
                      <div>
                        <p className="karya-caption text-[var(--karya-text-muted)]">
                          Applied
                        </p>
                        <p className="mt-1 text-[16px] leading-6 font-semibold tabular-nums">
                          {Number(b.pending).toFixed(1)}
                        </p>
                      </div>
                      <div>
                        <p className="karya-caption text-[var(--karya-text-muted)]">
                          Taken
                        </p>
                        <p className="mt-1 text-[16px] leading-6 font-semibold tabular-nums">
                          {Number(b.used).toFixed(1)}
                        </p>
                      </div>
                      <div>
                        <p className="karya-caption text-[var(--karya-text-muted)]">
                          LWP
                        </p>
                        <p className="mt-1 text-[16px] leading-6 font-semibold tabular-nums">
                          {typeLwp.toFixed(1)}
                        </p>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </>
        )}

        {leaveView === "request" && (
          <div className="space-y-4">
            <Card>
              <div className="flex items-center gap-3">
                <span className="flex h-12 w-12 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]">
                  <Pencil className="h-5 w-5" aria-hidden="true" />
                </span>
                <div>
                  <h2 className="karya-section-title text-[var(--karya-text-primary)]">
                    Apply for Leave
                  </h2>
                  <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    Fill in the details below to submit your request.
                  </p>
                </div>
              </div>
            </Card>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                applyMutation.mutate();
              }}
              className="space-y-4"
            >
              <div className="flex flex-col gap-2">
                <label
                  htmlFor="leave_type"
                  className="karya-caption text-[var(--karya-text-primary)]"
                >
                  Leave Type
                </label>
                <select
                  id="leave_type"
                  required
                  value={leaveTypeId}
                  onChange={(e) => setLeaveTypeId(e.target.value)}
                  className={selectClass}
                >
                  <option value="">Select Leave Type</option>
                  {balances.map((b) => (
                    <option key={b.leave_type_id} value={b.leave_type_id}>
                      {b.leave_name} ({b.leave_code}) — {b.available} avail
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex flex-col gap-2">
                <p className="karya-caption text-[var(--karya-text-primary)]">
                  Day Type
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <button
                    type="button"
                    aria-pressed={dayMode === "full"}
                    onClick={() => setFullOrHalf("full")}
                    className={`flex min-h-12 items-center justify-between rounded-[var(--karya-radius-md)] border px-4 text-[16px] leading-6 ${
                      dayMode === "full"
                        ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]"
                        : "border-[var(--karya-border-default)] text-[var(--karya-text-secondary)]"
                    }`}
                  >
                    Full Day
                    <span
                      className={`h-4 w-4 rounded-full border ${
                        dayMode === "full"
                          ? "border-[var(--karya-brand)] bg-[var(--karya-brand)]"
                          : "border-[var(--karya-border-strong)]"
                      }`}
                    />
                  </button>
                  <button
                    type="button"
                    aria-pressed={dayMode === "half"}
                    onClick={() => setFullOrHalf("half")}
                    className={`flex min-h-12 items-center justify-between rounded-[var(--karya-radius-md)] border px-4 text-[16px] leading-6 ${
                      dayMode === "half"
                        ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]"
                        : "border-[var(--karya-border-default)] text-[var(--karya-text-secondary)]"
                    }`}
                  >
                    Half Day
                    <span
                      className={`h-4 w-4 rounded-full border ${
                        dayMode === "half"
                          ? "border-[var(--karya-brand)] bg-[var(--karya-brand)]"
                          : "border-[var(--karya-border-strong)]"
                      }`}
                    />
                  </button>
                </div>
              </div>

              <p className="karya-caption text-[var(--karya-text-primary)]">
                Leave Dates
              </p>
              <div className="grid grid-cols-2 gap-2 sm:gap-4">
                <Input
                  label="From"
                  type="date"
                  required
                  value={startDate}
                  onChange={(e) => {
                    setStartDate(e.target.value);
                    if (dayMode === "half") setEndDate(e.target.value);
                  }}
                />
                <Input
                  label="To"
                  type="date"
                  required
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  disabled={dayMode === "half"}
                />
              </div>

              {dayMode === "half" && (
                <div className="flex flex-col gap-2">
                  <label
                    htmlFor="half_session"
                    className="karya-caption text-[var(--karya-text-primary)]"
                  >
                    Half-day session
                  </label>
                  <select
                    id="half_session"
                    className={selectClass}
                    value={startSession}
                    onChange={(e) => {
                      setStartSession(e.target.value);
                      setEndSession(e.target.value);
                    }}
                  >
                    <option value="FIRST_HALF">First half</option>
                    <option value="SECOND_HALF">Second half</option>
                  </select>
                </div>
              )}

              <p className="karya-caption text-[var(--karya-text-muted)]">
                Night-shift leave is filed on the shift start date.
              </p>

              {preview && (
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-subtle)] p-4 text-[16px] leading-6">
                  <p className="font-semibold">
                    Net Chargeable: {preview.chargeable_days} day(s) • Sandwich:{" "}
                    {preview.sandwich_days}
                  </p>
                  <p className="mt-2 karya-caption text-[var(--karya-text-secondary)]">
                    Cross-Month Split:{" "}
                    {Object.entries(preview.month_split)
                      .map(([m, d]) => `${m}: ${d}d`)
                      .join(", ")}
                  </p>
                  {!preview.sufficient_balance && (
                    <p className="mt-2 karya-caption font-medium text-[var(--karya-danger-fg)]">
                      Insufficient balance ({preview.available_balance}{" "}
                      available)
                    </p>
                  )}
                </div>
              )}

              <div className="flex flex-col gap-2">
                <label
                  htmlFor="leave_reason"
                  className="karya-caption text-[var(--karya-text-primary)]"
                >
                  Reason
                  <span
                    className="ml-1 text-[var(--karya-danger-fg)]"
                    aria-hidden="true"
                  >
                    *
                  </span>
                </label>
                <textarea
                  id="leave_reason"
                  required
                  minLength={3}
                  rows={4}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Why are you taking this leave?"
                  className="min-h-24 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-4 py-3 text-[16px] leading-6 text-[var(--karya-text-primary)] placeholder:text-[var(--karya-text-muted)]"
                />
              </div>

              {contactPhone && (
                <Input
                  label="Contact Number"
                  value={contactPhone}
                  readOnly
                  helperText="From your KaryaHR employee profile."
                />
              )}

              <div className="flex justify-end gap-2 pt-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setLeaveView("summary")}
                >
                  Cancel
                </Button>
                <Button type="submit" loading={applyMutation.isPending}>
                  Submit Request
                </Button>
              </div>
            </form>
          </div>
        )}

        {leaveView === "history" && (
          <DataTable
            columns={cols}
            rows={requestsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={requestsQ.isLoading}
            emptyTitle="No leave requests yet"
            emptyDescription="Apply for leave to see live Sandwich and Cross-Month balance previews."
            emptyAction={
              <Button variant="outline" onClick={() => setLeaveView("request")}>
                Apply Leave
              </Button>
            }
          />
        )}
      </div>

      <Drawer
        open={Boolean(ledgerType)}
        onClose={() => setLedgerType(null)}
        title={`${ledgerType?.leave_name ?? ""} Audit Ledger`}
      >
        <ul className="divide-y divide-[var(--karya-border-default)] text-[16px] leading-6">
          {(ledgerQ.data ?? []).map((entry) => (
            <li
              key={entry.id}
              className="flex items-start justify-between gap-3 py-3"
            >
              <div>
                <p className="font-medium capitalize">
                  {entry.entry_type.replace("_", " ")}
                </p>
                <p className="karya-caption text-[var(--karya-text-secondary)]">
                  {entry.reason}
                </p>
              </div>
              <span className="font-mono font-semibold">
                {entry.delta_days}
              </span>
            </li>
          ))}
        </ul>
      </Drawer>
    </AppShell>
  );
}
