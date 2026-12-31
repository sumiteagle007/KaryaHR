"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Calculator,
  FileText,
  LogOut,
  Plus,
  RotateCcw,
  ShieldOff,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface ExitRow {
  id: string;
  employee_id: string;
  emp_code: string;
  emp_name: string;
  separation_type: string;
  resignation_date: string;
  calculated_lwd: string;
  approved_lwd: string | null;
  notice_buyout_days: string;
  notice_shortfall_days: string;
  encashable_leave_days: string;
  status: string;
  fnf_summary: {
    net_settlement?: string;
    gross_pay?: string;
    total_deductions?: string;
    loan_recovery?: string;
    lines?: Array<{ name: string; category: string; amount: string }>;
  };
  access_revoked_at: string | null;
}

const exitTone: Record<string, BadgeTone> = {
  initiated: "warning",
  approved: "info",
  fnf_computed: "info",
  completed: "success",
  withdrawn: "neutral",
};

export default function ExitsPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canCreate = Boolean(me?.permissions.includes("exit.create"));
  const canComputeFnf = Boolean(
    me?.permissions.includes("payroll.run.edit") &&
    me?.sensitive_flags.includes("payroll.run.view"),
  );
  const canComplete = Boolean(me?.permissions.includes("exit.approve"));

  const [createOpen, setCreateOpen] = React.useState(false);
  const [selfResignOpen, setSelfResignOpen] = React.useState(false);
  const [selectedExit, setSelectedExit] = React.useState<ExitRow | null>(null);
  const [employeeId, setEmployeeId] = React.useState("");
  const [sepType, setSepType] = React.useState("resignation");
  const [resDate, setResDate] = React.useState("2026-12-17");
  const [noticeDays, setNoticeDays] = React.useState("30");
  const [shortfallDays, setShortfallDays] = React.useState("0");
  const [selfReason, setSelfReason] = React.useState("");

  const exitsQ = useQuery({
    queryKey: ["exits", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<ExitRow[]>("/exits", { token }),
  });

  const employeesQ = useQuery({
    queryKey: ["employees", "exit-picker", me?.tenant_id],
    enabled: Boolean(token && canCreate),
    queryFn: () =>
      apiFetch<{
        items: {
          id: string;
          emp_code: string;
          first_name: string;
          last_name: string;
          work_email: string;
          status: string;
        }[];
      }>("/employees?page=1&page_size=100", { token }),
  });

  const createMut = useMutation({
    mutationFn: () =>
      apiFetch<ExitRow>("/exits", {
        method: "POST",
        token,
        body: JSON.stringify({
          employee_id: employeeId,
          separation_type: sepType,
          resignation_date: resDate,
          notice_period_days: Number(noticeDays),
          notice_shortfall_days: shortfallDays || "0",
        }),
      }),
    onSuccess: () => {
      setCreateOpen(false);
      setEmployeeId("");
      void queryClient.invalidateQueries({ queryKey: ["exits"] });
      pushToast({ tone: "success", title: "Separation record initiated." });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to initiate separation.",
      });
    },
  });

  const fnfMut = useMutation({
    mutationFn: (exitId: string) =>
      apiFetch<ExitRow>(`/exits/${exitId}/compute-fnf`, {
        method: "POST",
        token,
      }),
    onSuccess: (updated) => {
      setSelectedExit(updated);
      void queryClient.invalidateQueries({ queryKey: ["exits"] });
      pushToast({
        tone: "success",
        title: "Full & Final (F&F) settlement computed.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Failed to compute F&F.",
      });
    },
  });

  const completeMut = useMutation({
    mutationFn: (exitId: string) =>
      apiFetch<ExitRow>(`/exits/${exitId}/complete`, { method: "POST", token }),
    onSuccess: (updated) => {
      setSelectedExit(updated);
      void queryClient.invalidateQueries({ queryKey: ["exits"] });
      pushToast({
        tone: "warning",
        title: "Exit completed & workspace JWT access revoked (<1s).",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Failed to complete exit.",
      });
    },
  });

  const selfResignMut = useMutation({
    mutationFn: () =>
      apiFetch<ExitRow>("/exits/my/resign", {
        method: "POST",
        token,
        body: JSON.stringify({
          resignation_date: resDate,
          notice_period_days: Number(noticeDays),
          reason: selfReason,
        }),
      }),
    onSuccess: () => {
      setSelfResignOpen(false);
      setSelfReason("");
      void queryClient.invalidateQueries({ queryKey: ["exits"] });
      pushToast({
        tone: "success",
        title: "ESS resignation submitted for approval.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to submit resignation.",
      });
    },
  });

  const withdrawMut = useMutation({
    mutationFn: (exitId: string) =>
      apiFetch<ExitRow>(`/exits/${exitId}/withdraw`, { method: "POST", token }),
    onSuccess: (updated) => {
      setSelectedExit(updated);
      void queryClient.invalidateQueries({ queryKey: ["exits"] });
      pushToast({ tone: "info", title: "Resignation withdrawn." });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to withdraw resignation.",
      });
    },
  });

  const downloadExitLetter = async (
    exitId: string,
    letterType: "relieving" | "experience",
  ) => {
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    const res = await fetch(`${base}/exits/${exitId}/letters/${letterType}`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    if (!res.ok) {
      pushToast({ tone: "danger", title: "Letter PDF download failed." });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${letterType}_letter_${exitId.slice(0, 8)}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const columns: DataColumn<ExitRow>[] = [
    {
      key: "emp_code",
      header: "Emp ID",
      render: (r) => (
        <span className="font-mono karya-caption">{r.emp_code}</span>
      ),
    },
    {
      key: "emp_name",
      header: "Employee",
      render: (r) => <span className="font-medium">{r.emp_name}</span>,
    },
    {
      key: "type",
      header: "Type",
      render: (r) => formatLabel(r.separation_type),
    },
    {
      key: "lwd",
      header: "LWD",
      render: (r) => (
        <span className="tabular-nums">
          {r.approved_lwd ?? r.calculated_lwd}
        </span>
      ),
    },
    {
      key: "fnf",
      header: "Net F&F (INR)",
      align: "right",
      render: (r) => (
        <span className="tabular-nums font-medium">
          {r.fnf_summary.net_settlement
            ? `₹${r.fnf_summary.net_settlement}`
            : "—"}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={exitTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <PageHeader
            title="Exits & F&F"
            description="Separations, settlement, and last-working-day access."
          />
          <div className="flex flex-wrap gap-2">
            {Boolean(me?.employee_id) && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => setSelfResignOpen(true)}
              >
                <LogOut className="h-4 w-4" />
                <span>Submit My Resignation</span>
              </Button>
            )}
            {canCreate && (
              <Button size="sm" onClick={() => setCreateOpen(true)}>
                <Plus className="h-4 w-4" />
                <span>Initiate Separation</span>
              </Button>
            )}
          </div>
        </div>

        <DataTable
          columns={columns}
          rows={exitsQ.data ?? []}
          rowKey={(r) => r.id}
          isLoading={exitsQ.isLoading}
          onRowClick={(r) => setSelectedExit(r)}
          emptyTitle="No active separations"
          emptyDescription="Initiated separations and F&F settlements will appear here."
        />
      </div>

      <Drawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Initiate HR Separation"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            createMut.mutate();
          }}
          className="space-y-4"
        >
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Employee *
            </label>
            <select
              aria-label="Employee"
              required
              value={employeeId}
              onChange={(e) => setEmployeeId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="">Select employee...</option>
              {(employeesQ.data?.items ?? [])
                .filter((emp) => emp.status !== "exited")
                .map((emp) => (
                  <option key={emp.id} value={emp.id}>
                    {emp.emp_code} — {emp.first_name} {emp.last_name} (
                    {emp.work_email})
                  </option>
                ))}
            </select>
          </div>
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Separation Type
            </label>
            <select
              value={sepType}
              onChange={(e) => setSepType(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="resignation">Resignation</option>
              <option value="termination">Termination</option>
              <option value="contract_end">Contract End</option>
              <option value="absconding">Absconding</option>
              <option value="retirement">Retirement</option>
            </select>
          </div>
          <Input
            label="Resignation / Notice Date"
            type="date"
            required
            value={resDate}
            onChange={(e) => setResDate(e.target.value)}
          />
          <Input
            label="Notice Period (Days)"
            type="number"
            value={noticeDays}
            onChange={(e) => setNoticeDays(e.target.value)}
          />
          <Input
            label="Notice Shortfall Recovery (Days)"
            type="number"
            value={shortfallDays}
            onChange={(e) => setShortfallDays(e.target.value)}
          />
          <Button type="submit" loading={createMut.isPending}>
            Create Separation Record
          </Button>
        </form>
      </Drawer>

      <Drawer
        open={selfResignOpen}
        onClose={() => setSelfResignOpen(false)}
        title="Submit My Resignation (ESS)"
      >
        <div className="space-y-4">
          <Input
            label="Resignation Date"
            type="date"
            required
            value={resDate}
            onChange={(e) => setResDate(e.target.value)}
          />
          <Input
            label="Notice Period (Days)"
            type="number"
            value={noticeDays}
            onChange={(e) => setNoticeDays(e.target.value)}
          />
          <Input
            label="Reason / Notes for Manager & HR"
            placeholder="Personal / career growth..."
            value={selfReason}
            onChange={(e) => setSelfReason(e.target.value)}
          />
          <Button
            loading={selfResignMut.isPending}
            onClick={() => selfResignMut.mutate()}
          >
            Submit Resignation Request
          </Button>
        </div>
      </Drawer>

      <Drawer
        open={Boolean(selectedExit)}
        onClose={() => setSelectedExit(null)}
        title={
          selectedExit
            ? `${selectedExit.emp_name} (${selectedExit.emp_code})`
            : "Exit Detail"
        }
        width="lg"
      >
        {selectedExit && (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] p-3.5 text-[16px] leading-6">
              <div>
                <div className="karya-caption text-[var(--karya-text-muted)]">
                  Approved LWD
                </div>
                <div className="font-semibold">
                  {selectedExit.approved_lwd ?? selectedExit.calculated_lwd}
                </div>
              </div>
              <div>
                <div className="karya-caption text-[var(--karya-text-muted)]">
                  Encashable Leave
                </div>
                <div className="font-semibold tabular-nums">
                  {selectedExit.encashable_leave_days} day(s)
                </div>
              </div>
            </div>

            {selectedExit.fnf_summary.lines &&
              selectedExit.fnf_summary.lines.length > 0 && (
                <div className="space-y-2">
                  <h3 className="text-[16px] leading-6 font-semibold">
                    F&amp;F Settlement Breakdown
                  </h3>
                  {selectedExit.fnf_summary.lines.map((ln, idx) => (
                    <div
                      key={idx}
                      className="flex justify-between border-b border-[var(--karya-border-default)] py-2 text-[16px] leading-6"
                    >
                      <span>{ln.name}</span>
                      <span className="tabular-nums font-medium">
                        ₹{ln.amount}
                      </span>
                    </div>
                  ))}
                  <div className="flex justify-between pt-2 text-[16px] leading-6 font-semibold">
                    <span>Net F&amp;F Settlement</span>
                    <span className="tabular-nums text-[var(--karya-brand)]">
                      ₹{selectedExit.fnf_summary.net_settlement}
                    </span>
                  </div>
                </div>
              )}

            <div className="flex flex-wrap gap-3 pt-2">
              {canComputeFnf &&
                (selectedExit.status === "initiated" ||
                  selectedExit.status === "approved" ||
                  selectedExit.status === "fnf_computed") && (
                  <Button
                    variant="secondary"
                    loading={fnfMut.isPending}
                    onClick={() => fnfMut.mutate(selectedExit.id)}
                  >
                    <Calculator className="h-4 w-4" />
                    <span>Compute F&amp;F Settlement</span>
                  </Button>
                )}
              {selectedExit.status !== "completed" &&
                selectedExit.status !== "withdrawn" && (
                  <Button
                    variant="secondary"
                    loading={withdrawMut.isPending}
                    onClick={() => withdrawMut.mutate(selectedExit.id)}
                  >
                    <RotateCcw className="h-4 w-4" />
                    <span>Withdraw Resignation</span>
                  </Button>
                )}
              {canComplete && selectedExit.status === "fnf_computed" && (
                <Button
                  variant="destructive"
                  loading={completeMut.isPending}
                  onClick={() => completeMut.mutate(selectedExit.id)}
                >
                  <ShieldOff className="h-4 w-4" />
                  <span>Complete Exit &amp; Revoke Access</span>
                </Button>
              )}
              {selectedExit.status === "completed" && (
                <>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      void downloadExitLetter(selectedExit.id, "relieving")
                    }
                  >
                    <FileText className="h-4 w-4" />
                    <span>Relieving Letter PDF</span>
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      void downloadExitLetter(selectedExit.id, "experience")
                    }
                  >
                    <FileText className="h-4 w-4" />
                    <span>Experience Letter PDF</span>
                  </Button>
                </>
              )}
            </div>
          </div>
        )}
      </Drawer>
    </AppShell>
  );
}
