"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface AssignedSow {
  sow_id: string;
  sow_name: string;
  rcm_client_id: string | null;
  hourly_target: string | null;
  uom: string | null;
}

interface SheetItem {
  id: string;
  sow_id: string;
  sow_name: string;
  submitted_qty: string;
  rejected_qty: string;
  earned_mins: string;
  uom: string;
}

interface AuxLog {
  id: string;
  aux_type: string;
  reason_code: string;
  minutes: number;
  status: string;
}

interface Sheet {
  id: string;
  employee_id: string;
  work_date: string;
  shift_name: string | null;
  worked_mins: number;
  break_mins: number;
  training_mins: number;
  downtime_mins: number;
  net_productive_mins: number;
  expected_net_mins: number;
  raw_efficiency_pct: string | null;
  adjusted_efficiency_pct: string | null;
  utilization_pct: string | null;
  is_provisional: boolean;
  unassigned_shift: boolean;
  remarks: string | null;
  status: string;
  is_payroll_locked: boolean;
  day_tag: string;
  remarks_required: boolean;
  items: SheetItem[];
  aux_logs: AuxLog[];
  assigned_sows: AssignedSow[];
}

interface Dashboard {
  work_date: string;
  team_adjusted_efficiency_pct: string | null;
  team_utilization_pct: string | null;
  rows: Array<{
    sheet_id: string;
    employee_id: string;
    employee_name: string;
    status: string;
    is_provisional: boolean;
    net_productive_mins: number;
    adjusted_efficiency_pct: string | null;
    utilization_pct: string | null;
    day_tag: string;
    unassigned_shift: boolean;
  }>;
}

interface SowRow {
  id: string;
  name: string;
  rcm_phase: string;
  uom: string;
  is_active: boolean;
}

interface ClientRow {
  id: string;
  name: string;
  specialty: string | null;
}

const tone: Record<string, BadgeTone> = {
  DRAFT: "neutral",
  SUBMITTED: "warning",
  APPROVED: "success",
  REJECTED: "danger",
};

function hours(mins: number): string {
  return (mins / 60).toFixed(2);
}

function pct(value: string | null): string {
  return value == null ? "—" : `${value}%`;
}

export default function ProductionPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const canApprove = Boolean(me?.permissions.includes("production.approve"));
  const canCatalog = Boolean(me?.permissions.includes("production.catalog"));
  const [tab, setTab] = React.useState("sheet");

  const sheetQ = useQuery({
    queryKey: ["production", "today", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<Sheet>("/production/sheets/today", { token }),
  });
  const dashQ = useQuery({
    queryKey: ["production", "dashboard", me?.tenant_id],
    enabled: Boolean(token && canApprove),
    queryFn: () => apiFetch<Dashboard>("/production/dashboard", { token }),
  });
  const sowsQ = useQuery({
    queryKey: ["production", "sows", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<SowRow[]>("/production/sows", { token }),
  });
  const clientsQ = useQuery({
    queryKey: ["production", "clients", me?.tenant_id],
    enabled: Boolean(token && canCatalog),
    queryFn: () => apiFetch<ClientRow[]>("/production/clients", { token }),
  });

  const sheet = sheetQ.data;
  const [qtyBySow, setQtyBySow] = React.useState<Record<string, string>>({});
  const [remarks, setRemarks] = React.useState("");
  const [auxType, setAuxType] = React.useState("TRAINING");
  const [auxReason, setAuxReason] = React.useState("COMPLIANCE_TRAINING");
  const [auxMinutes, setAuxMinutes] = React.useState("30");
  const [auxStart, setAuxStart] = React.useState("");
  const [auxEnd, setAuxEnd] = React.useState("");
  const [auxRows, setAuxRows] = React.useState<
    Array<{
      aux_type: string;
      reason_code: string;
      minutes: number;
      start_time?: string;
      end_time?: string;
    }>
  >([]);
  const [sowName, setSowName] = React.useState("");
  const [clientName, setClientName] = React.useState("");
  const [assignEmp, setAssignEmp] = React.useState("");
  const [assignSow, setAssignSow] = React.useState("");

  React.useEffect(() => {
    if (!sheet) return;
    const next: Record<string, string> = {};
    for (const sow of sheet.assigned_sows) next[sow.sow_id] = "0";
    for (const item of sheet.items) next[item.sow_id] = item.submitted_qty;
    setQtyBySow(next);
    setRemarks(sheet.remarks ?? "");
    setAuxRows(
      sheet.aux_logs.map((row) => ({
        aux_type: row.aux_type,
        reason_code: row.reason_code,
        minutes: row.minutes,
      })),
    );
  }, [sheet]);

  const saveMut = useMutation({
    mutationFn: (submit: boolean) =>
      apiFetch<Sheet>("/production/sheets/today", {
        method: "PUT",
        token,
        body: JSON.stringify({
          work_date: sheet?.work_date,
          remarks,
          submit,
          items: Object.entries(qtyBySow)
            .filter(([, qty]) => Number(qty) > 0)
            .map(([sow_id, submitted_qty]) => ({ sow_id, submitted_qty })),
          aux_logs: auxRows,
        }),
      }),
    onSuccess: (_data, submit) => {
      void queryClient.invalidateQueries({ queryKey: ["production"] });
      pushToast({
        tone: "success",
        title: submit ? "Production sheet submitted" : "Draft saved",
      });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not save production",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const decideMut = useMutation({
    mutationFn: ({ id, approved }: { id: string; approved: boolean }) =>
      apiFetch(`/production/sheets/${id}/decision`, {
        method: "POST",
        token,
        body: JSON.stringify({ approved, items: [], aux_logs: [] }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["production"] });
      pushToast({ tone: "success", title: "Production decision saved" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Approval failed",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const createSowMut = useMutation({
    mutationFn: () =>
      apiFetch("/production/sows", {
        method: "POST",
        token,
        body: JSON.stringify({
          name: sowName,
          rcm_phase: "MID_CYCLE",
          uom: "Claims",
        }),
      }),
    onSuccess: () => {
      setSowName("");
      void queryClient.invalidateQueries({ queryKey: ["production", "sows"] });
    },
  });

  const createClientMut = useMutation({
    mutationFn: () =>
      apiFetch("/production/clients", {
        method: "POST",
        token,
        body: JSON.stringify({ name: clientName }),
      }),
    onSuccess: () => {
      setClientName("");
      void queryClient.invalidateQueries({
        queryKey: ["production", "clients"],
      });
    },
  });

  const assignMut = useMutation({
    mutationFn: () =>
      apiFetch("/production/assignments", {
        method: "POST",
        token,
        body: JSON.stringify({
          employee_id: assignEmp,
          sow_id: assignSow,
          effective_from: sheet?.work_date,
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["production"] });
      pushToast({ tone: "success", title: "SOW assigned" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Assignment failed",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const dashCols: DataColumn<Dashboard["rows"][number]>[] = [
    { key: "name", header: "Employee", render: (r) => r.employee_name },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={tone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
    {
      key: "net",
      header: "Net hours",
      align: "right",
      render: (r) => hours(r.net_productive_mins),
    },
    {
      key: "eff",
      header: "Adj. efficiency",
      align: "right",
      render: (r) => pct(r.adjusted_efficiency_pct),
    },
    {
      key: "util",
      header: "Utilization",
      align: "right",
      render: (r) => pct(r.utilization_pct),
    },
    {
      key: "action",
      header: "Review",
      align: "right",
      render: (r) =>
        r.status === "SUBMITTED" && !r.is_provisional ? (
          <div className="flex justify-end gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                decideMut.mutate({ id: r.sheet_id, approved: false })
              }
            >
              Reject
            </Button>
            <Button
              size="sm"
              onClick={() =>
                decideMut.mutate({ id: r.sheet_id, approved: true })
              }
            >
              Approve
            </Button>
          </div>
        ) : r.is_provisional ? (
          <span className="karya-caption text-[var(--karya-text-muted)]">
            Waiting for OUT
          </span>
        ) : null,
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Production"
          description="Counts stay on the duty date from attendance. Do not enter patient names, member IDs, or SSNs."
        />

        <Tabs
          items={[
            { id: "sheet", label: "My sheet" },
            ...(canApprove ? [{ id: "team", label: "Team review" }] : []),
            ...(canCatalog ? [{ id: "setup", label: "SOW setup" }] : []),
          ]}
          activeId={tab}
          onChange={setTab}
        />

        {tab === "sheet" && sheet && (
          <div className="space-y-4">
            <Card className="p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    Duty date {sheet.work_date}
                  </p>
                  <p className="font-medium">
                    {sheet.shift_name ?? "Unassigned shift"}
                  </p>
                </div>
                <StatusBadge tone={tone[sheet.status] ?? "neutral"}>
                  {formatLabel(sheet.status)}
                </StatusBadge>
              </div>
              <p className="mt-3 text-[16px] leading-6">
                Worked {hours(sheet.worked_mins)} − Breaks{" "}
                {hours(sheet.break_mins)} − Training{" "}
                {hours(sheet.training_mins)} − Downtime{" "}
                {hours(sheet.downtime_mins)} = Net{" "}
                {hours(sheet.net_productive_mins)} hours
              </p>
              <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                Expected net {hours(sheet.expected_net_mins)} hours · Raw{" "}
                {pct(sheet.raw_efficiency_pct)} · Adjusted{" "}
                {pct(sheet.adjusted_efficiency_pct)} · Utilization{" "}
                {pct(sheet.utilization_pct)}
              </p>
              {sheet.is_provisional && (
                <p className="mt-2 text-[16px] leading-6 text-[var(--karya-warning-fg,inherit)]">
                  Provisional until the OUT punch or regularization. Remarks
                  wait until the duty is closed.
                </p>
              )}
              {sheet.unassigned_shift && (
                <p className="mt-2 text-[16px] leading-6">
                  No shift is assigned. A manager must review this sheet.
                </p>
              )}
              {sheet.day_tag !== "NONE" && (
                <p className="mt-2 text-[16px] leading-6">
                  {formatLabel(sheet.day_tag)}
                </p>
              )}
            </Card>

            <Card className="space-y-3 p-4">
              <h2 className="font-semibold">SOW quantities</h2>
              {(sheet.assigned_sows.length ? sheet.assigned_sows : []).map(
                (sow) => (
                  <div
                    key={sow.sow_id}
                    className="grid gap-2 sm:grid-cols-[1fr_140px] sm:items-end"
                  >
                    <div>
                      <p className="text-[16px] leading-6 font-medium">
                        {sow.sow_name}
                      </p>
                      <p className="karya-caption text-[var(--karya-text-muted)]">
                        Target {sow.hourly_target ?? "—"} / hour · {sow.uom}
                      </p>
                    </div>
                    <Input
                      label="Submitted qty"
                      type="number"
                      min={0}
                      value={qtyBySow[sow.sow_id] ?? "0"}
                      onChange={(e) =>
                        setQtyBySow((prev) => ({
                          ...prev,
                          [sow.sow_id]: e.target.value,
                        }))
                      }
                    />
                  </div>
                ),
              )}
              {sheet.assigned_sows.length === 0 && (
                <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  No SOW is assigned for this duty date. Ask your team leader to
                  assign one.
                </p>
              )}
            </Card>

            <Card className="space-y-3 p-4">
              <h2 className="font-semibold">Training and downtime</h2>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <label className="text-[16px] leading-6">
                  Type
                  <select
                    className="mt-1 h-10 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-3"
                    value={auxType}
                    onChange={(e) => setAuxType(e.target.value)}
                  >
                    <option value="TRAINING">Training</option>
                    <option value="DOWNTIME">Downtime</option>
                  </select>
                </label>
                <label className="text-[16px] leading-6">
                  Reason
                  <select
                    className="mt-1 h-10 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-3"
                    value={auxReason}
                    onChange={(e) => setAuxReason(e.target.value)}
                  >
                    <option value="CLIENT_CALIBRATION">
                      Client calibration
                    </option>
                    <option value="NEW_SOW_ONBOARDING">
                      New SOW onboarding
                    </option>
                    <option value="QA_FEEDBACK">QA feedback</option>
                    <option value="COMPLIANCE_TRAINING">
                      Compliance training
                    </option>
                    <option value="EHR_DOWN">EHR down</option>
                    <option value="VPN_ISSUE">VPN issue</option>
                    <option value="SYSTEM_HARDWARE">System hardware</option>
                    <option value="LOW_INVENTORY">Low inventory</option>
                    <option value="OTHER">Other</option>
                  </select>
                </label>
                <Input
                  label="Minutes"
                  type="number"
                  value={auxMinutes}
                  onChange={(e) => setAuxMinutes(e.target.value)}
                />
                <Input
                  label="Start (optional)"
                  type="datetime-local"
                  value={auxStart}
                  onChange={(e) => setAuxStart(e.target.value)}
                />
                <Input
                  label="End (optional)"
                  type="datetime-local"
                  value={auxEnd}
                  onChange={(e) => setAuxEnd(e.target.value)}
                />
              </div>
              <Button
                variant="outline"
                onClick={() =>
                  setAuxRows((rows) => [
                    ...rows,
                    {
                      aux_type: auxType,
                      reason_code: auxReason,
                      minutes: Number(auxMinutes) || 1,
                      start_time: auxStart
                        ? new Date(auxStart).toISOString()
                        : undefined,
                      end_time: auxEnd
                        ? new Date(auxEnd).toISOString()
                        : undefined,
                    },
                  ])
                }
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
                Add aux row
              </Button>
              <ul className="text-[16px] leading-6">
                {auxRows.map((row, idx) => (
                  <li key={`${row.reason_code}-${idx}`}>
                    {row.aux_type} · {row.reason_code} · {row.minutes} min
                  </li>
                ))}
              </ul>
            </Card>

            <Card className="space-y-3 p-4">
              <Input
                label={
                  sheet.remarks_required
                    ? "Remarks (required, min 10 characters)"
                    : "Remarks"
                }
                value={remarks}
                onChange={(e) => setRemarks(e.target.value)}
              />
              <p className="karya-caption text-[var(--karya-text-muted)]">
                Keep remarks operational. Patient identifiers, dates of birth,
                and SSNs are rejected.
              </p>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  loading={saveMut.isPending}
                  onClick={() => saveMut.mutate(false)}
                  disabled={sheet.is_payroll_locked}
                >
                  Save draft
                </Button>
                <Button
                  loading={saveMut.isPending}
                  onClick={() => saveMut.mutate(true)}
                  disabled={sheet.is_payroll_locked}
                >
                  Submit sheet
                </Button>
              </div>
            </Card>
          </div>
        )}

        {tab === "team" && dashQ.data && (
          <div className="space-y-3">
            <p className="text-[16px] leading-6">
              Team adjusted efficiency{" "}
              {pct(dashQ.data.team_adjusted_efficiency_pct)} · Utilization{" "}
              {pct(dashQ.data.team_utilization_pct)}
            </p>
            <DataTable
              columns={dashCols}
              rows={dashQ.data.rows}
              rowKey={(r) => r.sheet_id}
              isLoading={dashQ.isLoading}
              emptyTitle="No team sheets for this duty date"
              emptyDescription="Sheets appear after employees open production for the duty date."
            />
          </div>
        )}

        {tab === "setup" && (
          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="space-y-3 p-4">
              <h2 className="font-semibold">SOW catalog</h2>
              <Input
                label="Search or new SOW name"
                value={sowName}
                onChange={(e) => setSowName(e.target.value)}
              />
              <Button
                onClick={() => createSowMut.mutate()}
                disabled={sowName.trim().length < 2}
              >
                Add SOW
              </Button>
              <ul className="divide-y divide-[var(--karya-border-default)] text-[16px] leading-6">
                {(sowsQ.data ?? [])
                  .filter((s) =>
                    s.name.toLowerCase().includes(sowName.trim().toLowerCase()),
                  )
                  .map((s) => (
                    <li key={s.id} className="py-2">
                      {s.name} · {s.rcm_phase} · {s.uom}
                    </li>
                  ))}
              </ul>
            </Card>
            <Card className="space-y-3 p-4">
              <h2 className="font-semibold">RCM clients and assignment</h2>
              {me?.permissions.includes("production.catalog.global") && (
                <>
                  <Input
                    label="Client name"
                    value={clientName}
                    onChange={(e) => setClientName(e.target.value)}
                  />
                  <Button
                    onClick={() => createClientMut.mutate()}
                    disabled={clientName.trim().length < 2}
                  >
                    Add client
                  </Button>
                </>
              )}
              <ul className="text-[16px] leading-6">
                {(clientsQ.data ?? []).map((c) => (
                  <li key={c.id}>{c.name}</li>
                ))}
              </ul>
              <Input
                label="Employee ID"
                value={assignEmp}
                onChange={(e) => setAssignEmp(e.target.value)}
              />
              <label className="text-[16px] leading-6">
                SOW
                <select
                  className="mt-1 h-10 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-3"
                  value={assignSow}
                  onChange={(e) => setAssignSow(e.target.value)}
                >
                  <option value="">Select SOW</option>
                  {(sowsQ.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
              <Button
                onClick={() => assignMut.mutate()}
                disabled={!assignEmp || !assignSow}
              >
                Assign SOW
              </Button>
            </Card>
          </div>
        )}
      </div>
    </AppShell>
  );
}
