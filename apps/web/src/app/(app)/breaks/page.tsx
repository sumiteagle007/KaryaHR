"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { PageHeader, PageShell } from "@/components/ui/page-header";

interface BreakSession {
  id: string;
  work_date: string;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
  is_active: boolean;
}

interface BreakHistory {
  sessions: BreakSession[];
  breaks_by_date: Record<string, number>;
}

interface BreakReportRow {
  employee_id: string;
  employee_name: string;
  emp_code: string;
  reporting_manager: string | null;
  work_date: string;
  break_count: number;
  durations_seconds: number[];
  total_seconds: number;
}

interface PickerEmployee {
  id: string;
  emp_code: string;
  first_name: string;
  last_name: string;
}

function todayIso(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(
    new Date(),
  );
}

function formatDuration(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}m ${secs.toString().padStart(2, "0")}s`;
}

function formatTime(value: string | null): string {
  if (!value) return "In progress";
  return new Intl.DateTimeFormat("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Asia/Kolkata",
  }).format(new Date(value));
}

export default function BreaksPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const canReport = Boolean(
    me?.role_codes.some((role) =>
      [
        "company_owner",
        "company_admin",
        "hr_head",
        "hr_executive",
        "dept_head",
        "reporting_manager",
        "team_leader",
      ].includes(role),
    ),
  );
  const canPickEmployees = Boolean(me?.permissions.includes("emp.view"));

  const [tab, setTab] = React.useState("history");
  const [startDate, setStartDate] = React.useState(todayIso);
  const [endDate, setEndDate] = React.useState(todayIso);
  const [employeeId, setEmployeeId] = React.useState("");
  const [managerId, setManagerId] = React.useState("");
  const [now, setNow] = React.useState(() => Date.now());

  const historyQ = useQuery({
    queryKey: ["breaks", "history", me?.tenant_id, startDate, endDate],
    enabled: Boolean(token && me?.employee_id && tab === "history"),
    queryFn: () =>
      apiFetch<BreakHistory>(
        `/attendance/breaks/history?start_date=${startDate}&end_date=${endDate}`,
        { token },
      ),
  });

  const reportQ = useQuery({
    queryKey: [
      "breaks",
      "report",
      me?.tenant_id,
      startDate,
      endDate,
      employeeId,
      managerId,
    ],
    enabled: Boolean(token && canReport && tab === "report"),
    queryFn: () => {
      const params = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
      });
      if (employeeId) params.set("employee_id", employeeId);
      if (managerId) params.set("manager_id", managerId);
      return apiFetch<BreakReportRow[]>(
        `/attendance/breaks/report?${params.toString()}`,
        { token },
      );
    },
  });

  const pickerQ = useQuery({
    queryKey: ["employees", "picker", me?.tenant_id],
    enabled: Boolean(
      token && canReport && canPickEmployees && tab === "report",
    ),
    queryFn: () =>
      apiFetch<PickerEmployee[]>("/employees/picker?active_only=true", {
        token,
      }),
  });

  const todayQ = useQuery({
    queryKey: ["breaks", "today", me?.tenant_id],
    enabled: Boolean(token && me?.employee_id),
    queryFn: () =>
      apiFetch<{ active_break: BreakSession | null }>(
        "/attendance/breaks/today",
        { token },
      ),
  });

  React.useEffect(() => {
    if (!todayQ.data?.active_break) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [todayQ.data?.active_break]);

  const toggleBreak = useMutation({
    mutationFn: () =>
      apiFetch(
        todayQ.data?.active_break
          ? "/attendance/breaks/end"
          : "/attendance/breaks/start",
        {
          method: "POST",
          token,
        },
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["breaks"] });
      pushToast({
        tone: "success",
        title: todayQ.data?.active_break ? "Break ended" : "Break started",
      });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not update break",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const historyColumns: DataColumn<BreakSession>[] = [
    { key: "date", header: "Date", render: (row) => row.work_date },
    {
      key: "start",
      header: "Start Time",
      render: (row) => formatTime(row.started_at),
    },
    {
      key: "end",
      header: "End Time",
      render: (row) => formatTime(row.ended_at),
    },
    {
      key: "duration",
      header: "Duration",
      render: (row) => formatDuration(row.duration_seconds),
    },
    {
      key: "count",
      header: "Total Breaks for the day",
      render: (row) =>
        String(historyQ.data?.breaks_by_date[row.work_date] ?? 0),
    },
  ];

  const reportColumns: DataColumn<BreakReportRow>[] = [
    {
      key: "name",
      header: "Employee Name",
      render: (row) => row.employee_name,
    },
    { key: "code", header: "Employee Code", render: (row) => row.emp_code },
    {
      key: "manager",
      header: "Reporting Manager",
      render: (row) => row.reporting_manager ?? "—",
    },
    { key: "date", header: "Date", render: (row) => row.work_date },
    {
      key: "count",
      header: "Total Breaks Taken",
      render: (row) => String(row.break_count),
    },
    {
      key: "durations",
      header: "Individual Break Durations",
      render: (row) => row.durations_seconds.map(formatDuration).join(", "),
    },
    {
      key: "total",
      header: "Total Break Time",
      render: (row) => formatDuration(row.total_seconds),
    },
  ];

  return (
    <AppShell>
      <PageShell>
        <PageHeader
          title="Breaks"
          description="Start and end breaks, review your history, and monitor team break time."
          actions={
            me?.employee_id ? (
              <Button
                variant={todayQ.data?.active_break ? "destructive" : "primary"}
                loading={toggleBreak.isPending}
                onClick={() => toggleBreak.mutate()}
              >
                {todayQ.data?.active_break ? "End Break" : "Start Break"}
              </Button>
            ) : undefined
          }
        />

        {!me?.employee_id ? (
          <Card>
            <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              Start Break appears after this login is linked to an employee
              profile. Team break reports remain available for your role.
            </p>
          </Card>
        ) : todayQ.data?.active_break ? (
          <Card>
            <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              Break in progress
            </p>
            <p className="karya-kpi-value mt-1">
              {formatDuration(
                Math.max(
                  0,
                  Math.floor(
                    (now -
                      new Date(todayQ.data.active_break.started_at).getTime()) /
                      1000,
                  ),
                ),
              )}
            </p>
          </Card>
        ) : null}

        <Tabs
          items={[
            { id: "history", label: "View Break Details" },
            ...(canReport ? [{ id: "report", label: "Break Reports" }] : []),
          ]}
          activeId={tab}
          onChange={setTab}
        />

        <Card className="grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-4">
          <Input
            label="From"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
          <Input
            label="To"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
          {tab === "report" && canPickEmployees && (
            <>
              <div className="flex flex-col gap-2">
                <label className="text-[16px] leading-6 font-medium">
                  Employee
                </label>
                <select
                  aria-label="Filter by employee"
                  value={employeeId}
                  onChange={(e) => setEmployeeId(e.target.value)}
                  className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
                >
                  <option value="">All visible employees</option>
                  {(pickerQ.data ?? []).map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.emp_code} — {emp.first_name} {emp.last_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-col gap-2">
                <label className="text-[16px] leading-6 font-medium">
                  Reporting Manager
                </label>
                <select
                  aria-label="Filter by reporting manager"
                  value={managerId}
                  onChange={(e) => setManagerId(e.target.value)}
                  className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
                >
                  <option value="">All managers</option>
                  {(pickerQ.data ?? []).map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.emp_code} — {emp.first_name} {emp.last_name}
                    </option>
                  ))}
                </select>
              </div>
            </>
          )}
        </Card>

        {tab === "history" ? (
          <DataTable
            columns={historyColumns}
            rows={historyQ.data?.sessions ?? []}
            rowKey={(row) => row.id}
            isLoading={historyQ.isLoading}
            emptyTitle="No breaks in this date range"
            emptyDescription="Start a break to record the first session for today."
          />
        ) : (
          <DataTable
            columns={reportColumns}
            rows={reportQ.data ?? []}
            rowKey={(row) => `${row.employee_id}-${row.work_date}`}
            isLoading={reportQ.isLoading}
            emptyTitle="No break records for these filters"
            emptyDescription="Adjust the date range, employee, or reporting manager."
          />
        )}
      </PageShell>
    </AppShell>
  );
}
