"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CalendarDays,
  ChevronDown,
  Clock,
  CloudOff,
  MapPin,
  RefreshCw,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import {
  enqueueOfflinePunch,
  listQueuedPunches,
  removeQueuedPunch,
  type OfflineQueuedPunch,
} from "@/lib/offline-punch-queue";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Tabs } from "@/components/ui/tabs";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { ProgressRing } from "@/components/ui/progress-ring";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";
import {
  DistributionChart,
  type ChartDepth,
  type ChartKind,
} from "@/components/attendance/distribution-chart";

interface DailyItem {
  id: string;
  employee_id: string;
  employee_name: string;
  emp_code: string;
  work_date: string;
  shift_name: string | null;
  is_night_shift: boolean;
  first_in_utc: string | null;
  last_out_utc: string | null;
  source?: string | null;
  status: string;
  worked_mins: number;
  late_mins: number;
  ot_mins: number;
  is_locked: boolean;
}

interface TeamMember {
  employee_id: string;
  employee_name: string;
  emp_code: string;
}

interface LeaveReqItem {
  id: string;
  leave_type_id: string;
  start_date: string;
  end_date: string;
  chargeable_days: string;
  status: string;
}

interface LeaveTypeItem {
  id: string;
  code: string;
  is_paid: boolean;
}

const selectClass =
  "h-12 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-3 text-[16px] leading-6 text-[var(--karya-text-primary)] md:h-10";

function localIsoDate(value = new Date()): string {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function monthBounds(month: string): { start: string; end: string } {
  const [year, monthNum] = month.split("-").map(Number);
  const lastDay = new Date(year, monthNum, 0).getDate();
  return {
    start: `${month}-01`,
    end: `${month}-${String(lastDay).padStart(2, "0")}`,
  };
}

const MONTH_NAMES = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function monthTitle(month: string): string {
  const [year, monthNum] = month.split("-").map(Number);
  return `${MONTH_NAMES[(monthNum ?? 1) - 1]} ${year}`;
}

function dateParts(workDate: string): {
  day: string;
  weekday: string;
} {
  const date = new Date(`${workDate}T12:00:00+05:30`);
  return {
    day: String(date.getDate()),
    weekday: new Intl.DateTimeFormat("en-IN", {
      weekday: "short",
      timeZone: "Asia/Kolkata",
    }).format(date),
  };
}

function statusCode(status: string): string {
  if (status === "present") return "P";
  if (status === "half_day") return "HD";
  if (status === "absent") return "A";
  if (status === "missing_punch") return "MP";
  if (status === "holiday") return "H";
  if (status === "wo") return "DO";
  return status.slice(0, 2).toUpperCase();
}

function formatPunch(value: string | null, workDate?: string): string {
  if (!value) return "--:--";
  const localDate = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(value));
  const clock = new Intl.DateTimeFormat("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Asia/Kolkata",
  }).format(new Date(value));
  if (workDate && localDate !== workDate) return `${clock} next day`;
  return clock;
}

function overlapsMonth(start: string, end: string, month: string): boolean {
  const { start: monthStart, end: monthEnd } = monthBounds(month);
  return start <= monthEnd && end >= monthStart;
}

const attTone: Record<string, BadgeTone> = {
  present: "success",
  half_day: "warning",
  missing_punch: "warning",
  absent: "danger",
  holiday: "info",
  wo: "neutral",
};

export default function AttendancePage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [isWfh, setIsWfh] = React.useState(false);
  const [queued, setQueued] = React.useState<OfflineQueuedPunch[]>([]);
  const [regOpen, setRegOpen] = React.useState(false);
  const [view, setView] = React.useState<"summary" | "log">("summary");
  const [scope, setScope] = React.useState<"self" | "team">("self");
  const [chartKind, setChartKind] = React.useState<ChartKind>("bar");
  const [chartDepth, setChartDepth] = React.useState<ChartDepth>("2d");
  const teamRoles = new Set([
    "company_owner",
    "company_admin",
    "hr_head",
    "hr_executive",
    "dept_head",
    "reporting_manager",
    "team_leader",
  ]);
  const canViewTeam = (me?.role_codes ?? []).some((role) =>
    teamRoles.has(role),
  );

  const todayStr = localIsoDate();
  const [month, setMonth] = React.useState(todayStr.slice(0, 7));
  const monthRange = monthBounds(month);
  const [startDate, setStartDate] = React.useState(monthRange.start);
  const [endDate, setEndDate] = React.useState(
    monthRange.end > todayStr ? todayStr : monthRange.end,
  );
  const [employeeFilter, setEmployeeFilter] = React.useState("");
  const [shiftFilter, setShiftFilter] = React.useState("");
  const [exporting, setExporting] = React.useState(false);

  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("regularize") === "1") setRegOpen(true);
    if (params.get("view") === "history" || params.get("view") === "log") {
      setView("log");
    }
    if (params.get("scope") === "team") setScope("team");
  }, []);

  const [regDate, setRegDate] = React.useState("");
  const [regIn, setRegIn] = React.useState("");
  const [regOut, setRegOut] = React.useState("");
  const [regReason, setRegReason] = React.useState("");

  const applyMonth = (nextMonth: string) => {
    const bounds = monthBounds(nextMonth);
    setMonth(nextMonth);
    setStartDate(bounds.start);
    setEndDate(bounds.end > todayStr && nextMonth === todayStr.slice(0, 7) ? todayStr : bounds.end);
  };

  const teamMembersQ = useQuery({
    queryKey: ["attendance", "team-members", me?.tenant_id],
    enabled: Boolean(token && canViewTeam && scope === "team"),
    queryFn: () =>
      apiFetch<TeamMember[]>("/attendance/team-members", { token }),
  });

  const dailyQ = useQuery({
    queryKey: [
      "attendance",
      "daily",
      me?.tenant_id,
      startDate,
      endDate,
      scope,
      employeeFilter,
      shiftFilter,
    ],
    enabled: Boolean(token && (scope === "self" || canViewTeam)),
    queryFn: () => {
      const params = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
        scope,
      });
      if (scope === "team" && employeeFilter)
        params.set("employee_id", employeeFilter);
      if (scope === "team" && shiftFilter)
        params.set("shift_kind", shiftFilter);
      return apiFetch<DailyItem[]>(`/attendance/daily?${params.toString()}`, {
        token,
      });
    },
  });

  const leaveRequestsQ = useQuery({
    queryKey: ["leave", "requests", me?.tenant_id],
    enabled: Boolean(token && scope === "self"),
    queryFn: () => apiFetch<LeaveReqItem[]>("/leave/requests", { token }),
  });

  const leaveTypesQ = useQuery({
    queryKey: ["leave", "types", me?.tenant_id],
    enabled: Boolean(token && scope === "self"),
    queryFn: () => apiFetch<LeaveTypeItem[]>("/leave/types", { token }),
  });

  const downloadTeamReport = async () => {
    if (!token) return;
    setExporting(true);
    try {
      const params = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
      });
      if (employeeFilter) params.set("employee_id", employeeFilter);
      if (shiftFilter) params.set("shift_kind", shiftFilter);
      const base =
        process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
      const res = await fetch(
        `${base}/attendance/daily/export?${params.toString()}`,
        {
          headers: { Authorization: `Bearer ${token}` },
        },
      );
      if (!res.ok) throw new Error("Export failed");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `team-attendance-${startDate}-to-${endDate}.xlsx`;
      link.click();
      URL.revokeObjectURL(url);
    } catch {
      pushToast({
        tone: "error",
        title: "Could not download the attendance report",
      });
    } finally {
      setExporting(false);
    }
  };

  const syncOfflineQueue = React.useCallback(async () => {
    if (!token || !navigator.onLine) return;
    const pending = await listQueuedPunches();
    setQueued(pending);
    for (const item of pending) {
      try {
        await apiFetch("/attendance/punch", {
          method: "POST",
          token,
          body: JSON.stringify({
            punch_type: item.punch_type,
            source: "pwa",
            is_offline_synced: true,
            client_punch_utc: item.client_punch_utc,
            lat: item.lat,
            lng: item.lng,
            is_wfh: item.is_wfh,
          }),
        });
        await removeQueuedPunch(item.id);
      } catch {
        break;
      }
    }
    const remaining = await listQueuedPunches();
    setQueued(remaining);
    if (pending.length > remaining.length) {
      void queryClient.invalidateQueries({ queryKey: ["attendance"] });
      pushToast({ tone: "success", title: "Offline punches synced" });
    }
  }, [token, queryClient, pushToast]);

  React.useEffect(() => {
    void listQueuedPunches().then(setQueued);
    const onOnlineOrFocus = () => {
      if (document.visibilityState === "visible" || navigator.onLine) {
        void syncOfflineQueue();
      }
    };
    window.addEventListener("online", onOnlineOrFocus);
    document.addEventListener("visibilitychange", onOnlineOrFocus);
    return () => {
      window.removeEventListener("online", onOnlineOrFocus);
      document.removeEventListener("visibilitychange", onOnlineOrFocus);
    };
  }, [syncOfflineQueue]);

  const punchMutation = useMutation({
    mutationFn: async (punchType: "in" | "out") => {
      let lat: string | undefined;
      let lng: string | undefined;
      if ("geolocation" in navigator) {
        try {
          const pos = await new Promise<GeolocationPosition>(
            (resolve, reject) =>
              navigator.geolocation.getCurrentPosition(resolve, reject, {
                timeout: 5000,
              }),
          );
          lat = pos.coords.latitude.toFixed(6);
          lng = pos.coords.longitude.toFixed(6);
        } catch {
          // proceed for WFH or let backend enforce branch geofence policy
        }
      }

      if (!navigator.onLine) {
        await enqueueOfflinePunch({
          id: generateId(),
          punch_type: punchType,
          client_punch_utc: new Date().toISOString(),
          lat,
          lng,
          is_wfh: isWfh,
        });
        setQueued(await listQueuedPunches());
        return { offline: true };
      }

      return apiFetch<Record<string, unknown>>("/attendance/punch", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          punch_type: punchType,
          source: "pwa",
          lat,
          lng,
          is_wfh: isWfh,
        }),
      });
    },
    onSuccess: (res) => {
      if (
        typeof res === "object" &&
        res !== null &&
        "offline" in res &&
        Boolean((res as { offline?: boolean }).offline)
      ) {
        pushToast({
          tone: "success",
          title: "Saved offline — will sync when online",
        });
      } else {
        void queryClient.invalidateQueries({ queryKey: ["attendance"] });
        pushToast({ tone: "success", title: "Attendance punch recorded" });
      }
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not record punch",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const regMutation = useMutation({
    mutationFn: () => {
      const outDate =
        regOut <= regIn
          ? localIsoDate(
              new Date(
                new Date(`${regDate}T12:00:00+05:30`).getTime() + 86_400_000,
              ),
            )
          : regDate;
      return apiFetch("/attendance/regularizations", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          work_date: regDate,
          requested_in: new Date(`${regDate}T${regIn}:00+05:30`).toISOString(),
          requested_out: new Date(
            `${outDate}T${regOut}:00+05:30`,
          ).toISOString(),
          reason: regReason,
        }),
      });
    },
    onSuccess: () => {
      setRegOpen(false);
      pushToast({ tone: "success", title: "Regularization sent to manager" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Regularization blocked",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const rows = dailyQ.data ?? [];
  const showSource = rows.some((row) => Boolean(row.source));

  const workingDays = rows.filter(
    (row) => row.status !== "holiday" && row.status !== "wo",
  );
  const presentDays = workingDays.reduce((sum, row) => {
    if (row.status === "present") return sum + 1;
    if (row.status === "half_day") return sum + 0.5;
    return sum;
  }, 0);
  const absentDays = workingDays.filter(
    (row) => row.status === "absent" || row.status === "missing_punch",
  ).length;
  const percentPresent =
    workingDays.length === 0
      ? 0
      : Math.round((presentDays / workingDays.length) * 1000) / 10;

  const paidTypeIds = new Set(
    (leaveTypesQ.data ?? []).filter((type) => type.is_paid).map((type) => type.id),
  );
  const monthLeaves = (leaveRequestsQ.data ?? []).filter(
    (req) =>
      req.status === "approved" &&
      overlapsMonth(req.start_date, req.end_date, month),
  );
  const leaveDays = monthLeaves.reduce(
    (sum, req) => sum + Number(req.chargeable_days || 0),
    0,
  );
  const paidLeaveDays = monthLeaves
    .filter((req) => paidTypeIds.has(req.leave_type_id))
    .reduce((sum, req) => sum + Number(req.chargeable_days || 0), 0);
  const dayOffs = rows.filter((row) => row.status === "wo").length;
  const holidays = rows.filter((row) => row.status === "holiday").length;
  const calendarDays = Number(monthBounds(month).end.slice(-2));
  const paidDays = presentDays + dayOffs + holidays + paidLeaveDays;
  const isCurrentMonth = month === todayStr.slice(0, 7);
  const [yearValue, monthValue] = month.split("-");

  const chartSlices = [
    { name: "Absents", value: absentDays, color: "#f87171" },
    { name: "Day Offs", value: dayOffs, color: "#8b93ff" },
    { name: "Holidays", value: holidays, color: "#fb923c" },
    { name: "Leaves", value: leaveDays, color: "#fcd34d" },
    { name: "Presents", value: presentDays, color: "#34d399" },
  ];

  const columns: DataColumn<DailyItem>[] = [
    ...(scope === "team"
      ? [
          {
            key: "employee",
            header: "Employee",
            sortable: true,
            sortValue: (r: DailyItem) => r.employee_name,
            render: (r: DailyItem) => (
              <span>
                {r.employee_name}
                <span className="ml-2 whitespace-nowrap font-mono karya-caption text-[var(--karya-text-muted)]">
                  {r.emp_code}
                </span>
              </span>
            ),
          } satisfies DataColumn<DailyItem>,
        ]
      : []),
    {
      key: "date",
      header: "Work Date",
      sortable: true,
      sortValue: (r) => r.work_date,
      render: (r) => <span className="whitespace-nowrap">{r.work_date}</span>,
    },
    {
      key: "shift",
      header: "Shift",
      render: (r) => r.shift_name ?? (r.is_night_shift ? "Night" : "Day"),
    },
    {
      key: "punch_in",
      header: "Time in",
      render: (r) => formatPunch(r.first_in_utc),
    },
    {
      key: "punch_out",
      header: "Time out",
      render: (r) => formatPunch(r.last_out_utc, r.work_date),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={attTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
    ...(showSource
      ? [
          {
            key: "source",
            header: "Source",
            render: (r: DailyItem) => formatLabel(r.source),
          } satisfies DataColumn<DailyItem>,
        ]
      : []),
    {
      key: "worked",
      header: "Worked (hrs)",
      align: "right",
      render: (r) => `${(r.worked_mins / 60).toFixed(1)}h`,
    },
  ];

  const logRows = [...rows].sort((a, b) => b.work_date.localeCompare(a.work_date));

  return (
    <AppShell>
      <div className="space-y-6">
        {queued.length > 0 && (
          <div className="flex items-center justify-between rounded-[var(--karya-radius-md)] border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] px-4 py-3 text-[16px] leading-6 text-[var(--karya-warning-fg)]">
            <span className="flex items-center gap-2 font-medium">
              <CloudOff className="h-4 w-4" aria-hidden="true" />
              {queued.length} offline punch(es) pending sync
            </span>
            <Button
              size="sm"
              variant="outline"
              onClick={() => void syncOfflineQueue()}
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              Sync Now
            </Button>
          </div>
        )}

        <PageHeader
          title={
            scope === "team"
              ? "Team Attendance"
              : view === "log"
                ? "Daily log"
                : "Attendance summary"
          }
          description={
            scope === "team"
              ? "Attendance for the employees you are allowed to view."
              : "Month totals, punch in and out, and each day’s in, out, shift, status, and source."
          }
          actions={
            <Button variant="outline" onClick={() => setRegOpen(true)}>
              Request Regularization
            </Button>
          }
        />

        {canViewTeam && (
          <Tabs
            activeId={scope}
            onChange={(id) => setScope(id === "team" ? "team" : "self")}
            items={[
              { id: "self", label: "My Attendance" },
              { id: "team", label: "Team Attendance" },
            ]}
          />
        )}

        {scope === "self" && (
          <Tabs
            activeId={view}
            onChange={(id) => setView(id === "log" ? "log" : "summary")}
            items={[
              { id: "summary", label: "Summary" },
              { id: "log", label: "Daily log" },
            ]}
          />
        )}

        {scope === "team" && (
          <Card>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Input
                label="From date"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
              <Input
                label="To date"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
              <div className="flex flex-col gap-2">
                <label
                  htmlFor="team-employee"
                  className="karya-caption text-[var(--karya-text-primary)]"
                >
                  Employee
                </label>
                <select
                  id="team-employee"
                  value={employeeFilter}
                  onChange={(e) => setEmployeeFilter(e.target.value)}
                  className={selectClass}
                >
                  <option value="">All employees</option>
                  {(teamMembersQ.data ?? []).map((member) => (
                    <option key={member.employee_id} value={member.employee_id}>
                      {member.employee_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-col gap-2">
                <label
                  htmlFor="team-shift"
                  className="karya-caption text-[var(--karya-text-primary)]"
                >
                  Shift
                </label>
                <select
                  id="team-shift"
                  value={shiftFilter}
                  onChange={(e) => setShiftFilter(e.target.value)}
                  className={selectClass}
                >
                  <option value="">Day and night</option>
                  <option value="day">Day</option>
                  <option value="night">Night</option>
                </select>
              </div>
            </div>
            <div className="mt-4">
              <Button
                variant="outline"
                loading={exporting}
                onClick={() => void downloadTeamReport()}
              >
                Download Excel
              </Button>
            </div>
          </Card>
        )}

        {scope === "self" && view === "summary" && (
          <Card>
            <div className="flex items-center justify-between gap-4">
              <label className="flex min-w-0 items-center gap-3">
                <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]">
                  <CalendarDays className="h-5 w-5" aria-hidden="true" />
                </span>
                <span className="min-w-0">
                  <span className="karya-caption block text-[var(--karya-text-muted)]">
                    Showing data for
                  </span>
                  <span className="relative mt-1 inline-flex items-center gap-1">
                    <span className="pointer-events-none text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
                      {monthTitle(month)}
                    </span>
                    <ChevronDown
                      className="pointer-events-none h-4 w-4 text-[var(--karya-text-secondary)]"
                      aria-hidden="true"
                    />
                    <input
                      type="month"
                      aria-label="Showing data for"
                      value={month}
                      onChange={(e) => applyMonth(e.target.value)}
                      className="absolute inset-0 cursor-pointer opacity-0"
                    />
                  </span>
                </span>
              </label>
              {isCurrentMonth && (
                <span className="karya-caption shrink-0 rounded-full bg-[var(--karya-brand-soft)] px-3 py-1 text-[var(--karya-brand)]">
                  Current
                </span>
              )}
            </div>
          </Card>
        )}

        {scope === "self" && view === "log" && (
          <Card>
            <div className="grid grid-cols-3 gap-2">
              <label className="flex min-h-12 flex-col justify-center gap-1 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-2 py-1 md:min-h-10">
                <span className="karya-caption text-[var(--karya-text-muted)]">
                  Calendar
                </span>
                <select
                  id="log-calendar"
                  aria-label="Calendar"
                  className="w-full bg-transparent text-[16px] leading-6 text-[var(--karya-text-primary)]"
                  value="month"
                  disabled
                >
                  <option value="month">Month</option>
                </select>
              </label>
              <label className="flex min-h-12 flex-col justify-center gap-1 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-2 py-1 md:min-h-10">
                <span className="karya-caption text-[var(--karya-text-muted)]">
                  Year
                </span>
                <select
                  id="log-year"
                  aria-label="Year"
                  className="w-full bg-transparent text-[16px] leading-6 text-[var(--karya-text-primary)]"
                  value={yearValue}
                  onChange={(e) =>
                    applyMonth(`${e.target.value}-${monthValue}`)
                  }
                >
                  {[0, 1, 2].map((offset) => {
                    const year = String(Number(todayStr.slice(0, 4)) - offset);
                    return (
                      <option key={year} value={year}>
                        {year}
                      </option>
                    );
                  })}
                </select>
              </label>
              <label className="flex min-h-12 flex-col justify-center gap-1 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-2 py-1 md:min-h-10">
                <span className="karya-caption text-[var(--karya-text-muted)]">
                  Month
                </span>
                <select
                  id="log-month"
                  aria-label="Month"
                  className="w-full bg-transparent text-[16px] leading-6 text-[var(--karya-text-primary)]"
                  value={monthValue}
                  onChange={(e) => applyMonth(`${yearValue}-${e.target.value}`)}
                >
                  {MONTH_NAMES.map((name, index) => {
                    const value = String(index + 1).padStart(2, "0");
                    return (
                      <option key={value} value={value}>
                        {name.slice(0, 3)}
                      </option>
                    );
                  })}
                </select>
              </label>
            </div>
          </Card>
        )}

        {view === "summary" && scope === "self" && !me?.employee_id && (
          <Card>
            <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              Punch In and Punch Out appear after this login is linked to an
              employee profile.
            </p>
          </Card>
        )}

        {view === "summary" && scope === "self" && me?.employee_id && (
          <Card>
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-2">
                <h2 className="flex items-center gap-2 text-[16px] leading-6 font-semibold">
                  <Clock
                    className="h-4 w-4 text-[var(--karya-brand)]"
                    aria-hidden="true"
                  />
                  Active duty window
                </h2>
                <label className="inline-flex min-h-12 items-center gap-2 text-[16px] leading-6 text-[var(--karya-text-secondary)] md:min-h-10">
                  <input
                    type="checkbox"
                    checked={isWfh}
                    onChange={(e) => setIsWfh(e.target.checked)}
                  />
                  <span>Tag as Work From Home (WFH) / Field</span>
                </label>
              </div>
              <div className="flex gap-3">
                <Button
                  size="lg"
                  loading={punchMutation.isPending}
                  onClick={() => punchMutation.mutate("in")}
                >
                  <MapPin className="h-4 w-4" aria-hidden="true" />
                  Punch In
                </Button>
                <Button
                  size="lg"
                  variant="outline"
                  loading={punchMutation.isPending}
                  onClick={() => punchMutation.mutate("out")}
                >
                  Punch Out
                </Button>
              </div>
            </div>
          </Card>
        )}

        {view === "summary" && scope === "self" && (
          <>
            <Card>
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h2 className="karya-section-title text-[var(--karya-text-primary)]">
                    Attendance Overview
                  </h2>
                  <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    Performance for the period
                  </p>
                </div>
                <span className="karya-caption rounded-full bg-[var(--karya-brand-soft)] px-3 py-1 tabular-nums text-[var(--karya-brand)]">
                  {calendarDays.toFixed(2)} days
                </span>
              </div>
              <div className="mt-6 flex flex-wrap items-center justify-between gap-6">
                <div>
                  <p className="karya-caption text-[var(--karya-text-muted)]">
                    Present
                  </p>
                  <p className="karya-kpi-value mt-2 text-[var(--karya-text-primary)]">
                    {presentDays.toFixed(2)}{" "}
                    <span className="text-[16px] leading-6 font-medium text-[var(--karya-text-secondary)]">
                      days
                    </span>
                  </p>
                  <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    out of {workingDays.length.toFixed(2)} working
                  </p>
                </div>
                <ProgressRing value={percentPresent} label="present" />
              </div>
              <div className="mt-6 grid grid-cols-3 gap-2 sm:gap-3">
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-danger-border)] bg-[var(--karya-danger-bg)] p-4">
                  <p className="karya-caption text-[var(--karya-danger-fg)]">
                    Absent
                  </p>
                  <p className="mt-2 text-[20px] leading-7 font-semibold tabular-nums text-[var(--karya-danger-fg)]">
                    {absentDays.toFixed(2)}
                  </p>
                </div>
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] p-4">
                  <p className="karya-caption text-[var(--karya-warning-fg)]">
                    Leaves
                  </p>
                  <p className="mt-2 text-[20px] leading-7 font-semibold tabular-nums text-[var(--karya-warning-fg)]">
                    {leaveDays.toFixed(2)}
                  </p>
                </div>
                <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-success-border)] bg-[var(--karya-success-bg)] p-4">
                  <p className="karya-caption text-[var(--karya-success-fg)]">
                    Paid
                  </p>
                  <p className="mt-2 text-[20px] leading-7 font-semibold tabular-nums text-[var(--karya-success-fg)]">
                    {paidDays.toFixed(2)}
                  </p>
                </div>
              </div>
            </Card>

            <Card>
              <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
                <h2 className="karya-section-title text-[var(--karya-text-primary)]">
                  Distribution
                </h2>
                <div className="flex w-fit rounded-full bg-[var(--karya-bg-subtle)] p-1">
                  {(["2d", "3d"] as ChartDepth[]).map((depth) => (
                    <button
                      key={depth}
                      type="button"
                      onClick={() => setChartDepth(depth)}
                      className={`min-h-12 rounded-full px-4 text-[16px] leading-6 font-medium md:min-h-10 ${
                        chartDepth === depth
                          ? "bg-[var(--karya-brand-solid)] text-white"
                          : "text-[var(--karya-text-secondary)]"
                      }`}
                    >
                      {depth.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>
              <div className="mt-4 grid grid-cols-3 gap-2 rounded-[var(--karya-radius-md)] bg-[var(--karya-bg-subtle)] p-1">
                {(
                  [
                    ["bar", "Bar"],
                    ["pie", "Pie"],
                    ["donut", "Donut"],
                  ] as [ChartKind, string][]
                ).map(([kind, label]) => (
                  <button
                    key={kind}
                    type="button"
                    onClick={() => setChartKind(kind)}
                    className={`min-h-12 rounded-[var(--karya-radius-sm)] text-[16px] leading-6 font-medium md:min-h-10 ${
                      chartKind === kind
                        ? "bg-[var(--karya-brand-solid)] text-white"
                        : "text-[var(--karya-text-secondary)]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="mt-6">
                <DistributionChart
                  slices={chartSlices}
                  kind={chartKind}
                  depth={chartDepth}
                />
              </div>
            </Card>

            <Card>
              <h2 className="karya-section-title text-[var(--karya-text-primary)]">
                Attendance Breakup
              </h2>
              <ul className="mt-4 divide-y divide-[var(--karya-border-default)]">
                {chartSlices.map((slice) => (
                  <li
                    key={slice.name}
                    className="flex items-center justify-between gap-3 py-3 text-[16px] leading-6"
                  >
                    <span className="flex items-center gap-2 text-[var(--karya-text-secondary)]">
                      <span
                        className="h-3 w-3 rounded-full"
                        style={{ background: slice.color }}
                        aria-hidden="true"
                      />
                      {slice.name}
                    </span>
                    <span className="tabular-nums font-semibold text-[var(--karya-text-primary)]">
                      {slice.value.toFixed(2)}
                    </span>
                  </li>
                ))}
              </ul>
            </Card>
          </>
        )}

        {scope === "team" && (
          <DataTable
            columns={columns}
            rows={logRows}
            rowKey={(r) => r.id}
            isLoading={dailyQ.isLoading}
            emptyTitle="No team attendance for these filters"
            emptyDescription="Change the date, employee, or shift filter, or wait until those employees punch."
          />
        )}

        {scope === "self" && view === "log" && (
          <div className="space-y-3">
            {dailyQ.isLoading && (
              <Card>
                <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  Loading daily log…
                </p>
              </Card>
            )}
            {!dailyQ.isLoading && logRows.length === 0 && (
              <Card>
                <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  No attendance records for this month.
                </p>
              </Card>
            )}
            {logRows.map((row) => {
              const parts = dateParts(row.work_date);
              const timeIn = row.first_in_utc
                ? formatPunch(row.first_in_utc)
                : "N/A";
              const timeOut = row.last_out_utc
                ? formatPunch(row.last_out_utc, row.work_date)
                : "N/A";
              return (
                <article
                  key={row.id}
                  className="karya-glass-1 flex overflow-hidden rounded-[var(--karya-radius-md)]"
                >
                  <div className="flex w-20 shrink-0 flex-col items-center justify-center bg-[var(--karya-brand-solid)] px-2 py-4 text-white sm:w-24">
                    <p className="karya-kpi-value">{parts.day}</p>
                    <p className="karya-caption">{parts.weekday}</p>
                    <p className="karya-caption tabular-nums">
                      {row.work_date.slice(5, 7)}/{row.work_date.slice(0, 4)}
                    </p>
                  </div>
                  <div className="min-w-0 flex-1 space-y-3 p-3 sm:p-4">
                    <div className="grid grid-cols-2 gap-2 text-[16px] leading-6">
                      <p className="flex min-w-0 flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
                        <span className="text-[var(--karya-text-secondary)]">
                          Time In:
                        </span>
                        <span className="w-fit rounded-full bg-[var(--karya-info-bg)] px-2 py-1 tabular-nums text-[var(--karya-info-fg)]">
                          {timeIn}
                        </span>
                      </p>
                      <p className="flex min-w-0 flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
                        <span className="text-[var(--karya-text-secondary)]">
                          Time Out:
                        </span>
                        <span className="w-fit rounded-full bg-[var(--karya-danger-bg)] px-2 py-1 tabular-nums text-[var(--karya-danger-fg)]">
                          {timeOut}
                        </span>
                      </p>
                    </div>
                    <div className="flex items-start justify-between gap-3 text-[16px] leading-6">
                      <p className="min-w-0 text-[var(--karya-text-secondary)]">
                        Shift:{" "}
                        <span className="text-[var(--karya-text-primary)]">
                          {row.shift_name ??
                            (row.is_night_shift ? "Night" : "Day")}
                        </span>
                      </p>
                      <p className="flex shrink-0 items-center gap-2 text-[var(--karya-text-secondary)]">
                        Status:
                        <span
                          className="inline-flex h-8 min-w-8 items-center justify-center rounded-full border border-[var(--karya-border-strong)] px-2 karya-caption text-[var(--karya-text-primary)]"
                          title={formatLabel(row.status)}
                        >
                          {statusCode(row.status)}
                        </span>
                      </p>
                    </div>
                    <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                      Source:{" "}
                      <span className="text-[var(--karya-text-primary)]">
                        {row.source ? formatLabel(row.source) : "NA"}
                      </span>
                    </p>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>

      <Drawer
        open={regOpen}
        onClose={() => setRegOpen(false)}
        title="Attendance Regularization"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            regMutation.mutate();
          }}
          className="space-y-4"
        >
          <Input
            label="Work Date"
            type="date"
            required
            value={regDate}
            onChange={(e) => setRegDate(e.target.value)}
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <Input
              label="Correct In Time"
              type="time"
              required
              value={regIn}
              onChange={(e) => setRegIn(e.target.value)}
            />
            <Input
              label="Correct Out Time"
              type="time"
              required
              value={regOut}
              onChange={(e) => setRegOut(e.target.value)}
            />
          </div>
          <p className="karya-caption text-[var(--karya-text-muted)]">
            If the out time is earlier than the in time, it is stored on the
            next calendar day for Evening and Night shifts.
          </p>
          <Input
            label="Reason"
            required
            placeholder="Missed biometric punch during client visit"
            value={regReason}
            onChange={(e) => setRegReason(e.target.value)}
          />
          <div className="flex justify-end gap-2 pt-3">
            <Button variant="outline" onClick={() => setRegOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={regMutation.isPending}>
              Submit Request
            </Button>
          </div>
        </form>
      </Drawer>
    </AppShell>
  );
}
