"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Percent, Plus, Wallet } from "lucide-react";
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
import { KpiCard } from "@/components/ui/kpi-card";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface LeaveBalance {
  leave_type_id: string;
  leave_code: string;
  leave_name: string;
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
  const usedPercent =
    taken + remaining === 0
      ? 0
      : Math.round((taken / (taken + remaining)) * 1000) / 10;
  const applied = (requestsQ.data ?? []).filter(
    (row) => row.status === "pending",
  ).length;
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

        <Tabs
          activeId={leaveView}
          onChange={(id) =>
            setLeaveView(
              id === "request" || id === "history" ? id : "summary",
            )
          }
          items={[
            { id: "summary", label: "Summary" },
            { id: "request", label: "Request" },
            { id: "history", label: "History", count: requestsQ.data?.length },
          ]}
        />

        {leaveView === "summary" && (
          <>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <KpiCard
                label="Remaining"
                value={remaining.toFixed(2)}
                hint="Available across leave types"
                icon={<Wallet className="h-4 w-4" aria-hidden="true" />}
                domain="absence"
              />
              <KpiCard
                label="Used percent"
                value={`${usedPercent}%`}
                hint="Taken ÷ (taken + remaining)"
                icon={<Percent className="h-4 w-4" aria-hidden="true" />}
                domain="absence"
              />
              <KpiCard
                label="Applied"
                value={applied}
                hint={`${pendingDays.toFixed(2)} days pending`}
                icon={<CalendarDays className="h-4 w-4" aria-hidden="true" />}
                domain="absence"
              />
              <KpiCard
                label="Taken"
                value={taken.toFixed(2)}
                hint="Used days this leave year"
                icon={<CalendarDays className="h-4 w-4" aria-hidden="true" />}
                domain="absence"
              />
              <KpiCard
                label="LWP"
                value={lwpTaken.toFixed(2)}
                hint={lwpBalance ? "Leave without pay used" : "No LWP type"}
                icon={<Wallet className="h-4 w-4" aria-hidden="true" />}
                domain="absence"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {balances.map((b) => (
                <button
                  key={b.leave_type_id}
                  type="button"
                  onClick={() => setLedgerType(b)}
                  className="karya-glass-1 rounded-[var(--karya-radius-md)] p-4 text-left transition-[border-color,background-color] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:border-[var(--karya-glass-1-border-hover)]"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono karya-caption font-semibold text-[var(--karya-brand)]">
                      {b.leave_code}
                    </span>
                    <span className="karya-caption text-[var(--karya-text-muted)]">
                      View Ledger
                    </span>
                  </div>
                  <p className="mt-2 tabular-nums karya-kpi-value font-semibold">
                    {b.available}
                  </p>
                  <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    {b.leave_name}
                  </p>
                  <div className="mt-3 h-2 overflow-hidden rounded-full bg-[var(--karya-bg-subtle)]">
                    <div
                      className="h-full rounded-full bg-[var(--karya-brand)]"
                      style={{
                        width: `${Math.min(
                          100,
                          (Number(b.used) /
                            Math.max(Number(b.used) + Number(b.available), 1)) *
                            100,
                        )}%`,
                      }}
                    />
                  </div>
                  <p className="mt-2 karya-caption text-[var(--karya-text-muted)]">
                    Used {b.used} · Available {b.available}
                  </p>
                </button>
              ))}
            </div>
          </>
        )}

        {leaveView === "request" && (
          <Card>
            <h2 className="karya-section-title text-[var(--karya-text-primary)]">
              Request leave
            </h2>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                applyMutation.mutate();
              }}
              className="mt-6 space-y-4"
            >
              <div className="flex flex-col gap-2">
                <label
                  htmlFor="leave_type"
                  className="karya-caption text-[var(--karya-text-primary)]"
                >
                  Leave type
                </label>
                <select
                  id="leave_type"
                  required
                  value={leaveTypeId}
                  onChange={(e) => setLeaveTypeId(e.target.value)}
                  className={selectClass}
                >
                  <option value="">Select leave type...</option>
                  {balances.map((b) => (
                    <option key={b.leave_type_id} value={b.leave_type_id}>
                      {b.leave_name} ({b.leave_code}) — {b.available} avail
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex flex-col gap-2">
                <p className="karya-caption text-[var(--karya-text-primary)]">
                  Duration
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    aria-pressed={dayMode === "full"}
                    className={
                      dayMode === "full"
                        ? "border-[var(--karya-brand)] text-[var(--karya-brand)]"
                        : undefined
                    }
                    onClick={() => setFullOrHalf("full")}
                  >
                    Full day
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    aria-pressed={dayMode === "half"}
                    className={
                      dayMode === "half"
                        ? "border-[var(--karya-brand)] text-[var(--karya-brand)]"
                        : undefined
                    }
                    onClick={() => setFullOrHalf("half")}
                  >
                    Half day
                  </Button>
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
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

              <Input
                label="Reason"
                required
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />

              {contactPhone && (
                <Input
                  label="Contact"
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
          </Card>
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
