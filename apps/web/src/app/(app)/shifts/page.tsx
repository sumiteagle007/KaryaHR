"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { PageHeader } from "@/components/ui/page-header";

interface ShiftItem {
  id: string;
  name: string;
  start_time: string;
  end_time: string;
  is_night_shift: boolean;
  crosses_midnight: boolean;
  early_in_mins: number;
  late_out_mins: number;
}

interface AssignmentItem {
  id: string;
  employee_id: string;
  shift_id: string;
  shift_name: string | null;
  effective_from: string;
  effective_to: string | null;
}

interface RosterItem {
  id: string;
  employee_id: string;
  shift_id: string;
  roster_date: string;
  is_weekly_off: boolean;
}

interface EmployeeOption {
  id: string;
  emp_code: string;
  first_name: string;
  last_name: string;
}

function formatClock(value: string): string {
  return value.slice(0, 5);
}

export default function ShiftsPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const canEdit = Boolean(me?.permissions.includes("attendance.edit"));
  const [tab, setTab] = React.useState("catalog");
  const [addOpen, setAddOpen] = React.useState(false);
  const [name, setName] = React.useState("");
  const [startTime, setStartTime] = React.useState("08:00");
  const [endTime, setEndTime] = React.useState("17:00");
  const [nightLabel, setNightLabel] = React.useState(false);
  const [assignEmployeeId, setAssignEmployeeId] = React.useState("");
  const [assignShiftId, setAssignShiftId] = React.useState("");
  const [assignFrom, setAssignFrom] = React.useState("");
  const [rosterEmployeeId, setRosterEmployeeId] = React.useState("");
  const [rosterShiftId, setRosterShiftId] = React.useState("");
  const [rosterDate, setRosterDate] = React.useState("");
  const [rosterOff, setRosterOff] = React.useState(false);

  const shiftsQ = useQuery({
    queryKey: ["attendance", "shifts", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<ShiftItem[]>("/attendance/shifts", { token }),
  });
  const assignmentsQ = useQuery({
    queryKey: ["attendance", "shift-assignments", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<AssignmentItem[]>("/attendance/shift-assignments", { token }),
  });
  const rosterQ = useQuery({
    queryKey: ["onboarding", "shift-rosters", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<RosterItem[]>("/onboarding/shift-rosters", { token }),
  });
  const employeesQ = useQuery({
    queryKey: ["employees", "picker", me?.tenant_id],
    enabled: Boolean(token && canEdit),
    queryFn: () =>
      apiFetch<EmployeeOption[]>("/employees/picker?active_only=true", {
        token,
      }),
  });

  const employeeLabel = React.useMemo(() => {
    const map = new Map<string, string>();
    for (const emp of employeesQ.data ?? []) {
      map.set(emp.id, `${emp.emp_code} — ${emp.first_name} ${emp.last_name}`);
    }
    return map;
  }, [employeesQ.data]);
  const shiftLabel = React.useMemo(() => {
    const map = new Map<string, string>();
    for (const shift of shiftsQ.data ?? []) map.set(shift.id, shift.name);
    return map;
  }, [shiftsQ.data]);

  const createShift = useMutation({
    mutationFn: () =>
      apiFetch("/attendance/shifts", {
        method: "POST",
        token,
        body: JSON.stringify({
          name,
          start_time: `${startTime}:00`,
          end_time: `${endTime}:00`,
          is_night_shift: nightLabel,
        }),
      }),
    onSuccess: () => {
      setAddOpen(false);
      setName("");
      void queryClient.invalidateQueries({
        queryKey: ["attendance", "shifts"],
      });
      pushToast({ tone: "success", title: "Shift saved" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not save shift",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const assignShift = useMutation({
    mutationFn: () =>
      apiFetch("/attendance/shift-assignments", {
        method: "POST",
        token,
        body: JSON.stringify({
          employee_id: assignEmployeeId,
          shift_id: assignShiftId,
          effective_from: assignFrom,
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["attendance", "shift-assignments"],
      });
      pushToast({ tone: "success", title: "Shift assigned" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not assign shift",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const saveRoster = useMutation({
    mutationFn: () =>
      apiFetch("/onboarding/shift-rosters/bulk", {
        method: "POST",
        token,
        body: JSON.stringify({
          entries: [
            {
              employee_id: rosterEmployeeId,
              shift_id: rosterShiftId,
              roster_date: rosterDate,
              is_weekly_off: rosterOff,
            },
          ],
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["onboarding", "shift-rosters"],
      });
      pushToast({ tone: "success", title: "Roster day saved" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not save roster",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const shiftColumns: DataColumn<ShiftItem>[] = [
    {
      key: "name",
      header: "Shift",
      sortable: true,
      sortValue: (r) => r.name,
      render: (r) => r.name,
    },
    {
      key: "hours",
      header: "Hours",
      render: (r) =>
        `${formatClock(r.start_time)} – ${formatClock(r.end_time)}`,
    },
    {
      key: "cross",
      header: "Crosses midnight",
      render: (r) => (r.crosses_midnight ? "Yes" : "No"),
    },
    {
      key: "night",
      header: "Night label",
      render: (r) => (
        <StatusBadge tone={r.is_night_shift ? "info" : "success"}>
          {r.is_night_shift ? "Night" : "Day"}
        </StatusBadge>
      ),
    },
    {
      key: "window",
      header: "Punch window",
      render: (r) =>
        `${r.early_in_mins} min early / ${r.late_out_mins} min late`,
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <PageHeader
            title="Shifts & Rosters"
            description="Catalog, standing assignments, and day-level roster overrides."
          />
          {canEdit && (
            <Button onClick={() => setAddOpen(true)}>
              <span className="inline-flex items-center gap-2">
                <Plus className="h-4 w-4" aria-hidden="true" />
                Add Shift
              </span>
            </Button>
          )}
        </div>

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            { id: "catalog", label: "Shift catalog" },
            { id: "assignments", label: "Assignments" },
            { id: "roster", label: "Roster" },
          ]}
        />

        {tab === "catalog" && (
          <DataTable
            columns={shiftColumns}
            rows={shiftsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={shiftsQ.isLoading}
            emptyTitle="No shifts yet"
            emptyDescription="Add Morning, Overlap, Evening, and Night shifts for this company."
          />
        )}

        {tab === "assignments" && (
          <div className="space-y-4">
            {canEdit && (
              <Card>
                <form
                  className="grid gap-3 md:grid-cols-4"
                  onSubmit={(e) => {
                    e.preventDefault();
                    assignShift.mutate();
                  }}
                >
                  <SearchableSelect
                    label="Employee"
                    required
                    value={assignEmployeeId}
                    placeholder="Search employee"
                    options={(employeesQ.data ?? []).map((emp) => ({
                      id: emp.id,
                      label: `${emp.emp_code} — ${emp.first_name} ${emp.last_name}`,
                    }))}
                    onChange={setAssignEmployeeId}
                  />
                  <div className="flex flex-col gap-2">
                    <label
                      htmlFor="assign-shift"
                      className="text-[16px] leading-6 font-medium"
                    >
                      Shift
                    </label>
                    <select
                      id="assign-shift"
                      required
                      value={assignShiftId}
                      onChange={(e) => setAssignShiftId(e.target.value)}
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
                    >
                      <option value="">Select shift</option>
                      {(shiftsQ.data ?? []).map((shift) => (
                        <option key={shift.id} value={shift.id}>
                          {shift.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <Input
                    label="Effective from"
                    type="date"
                    required
                    value={assignFrom}
                    onChange={(e) => setAssignFrom(e.target.value)}
                  />
                  <div className="flex items-end">
                    <Button type="submit" loading={assignShift.isPending}>
                      Assign
                    </Button>
                  </div>
                </form>
              </Card>
            )}
            <DataTable
              columns={[
                {
                  key: "employee",
                  header: "Employee",
                  render: (r: AssignmentItem) =>
                    employeeLabel.get(r.employee_id) ?? r.employee_id,
                },
                {
                  key: "shift",
                  header: "Shift",
                  render: (r: AssignmentItem) =>
                    r.shift_name ?? shiftLabel.get(r.shift_id) ?? r.shift_id,
                },
                {
                  key: "from",
                  header: "From",
                  render: (r: AssignmentItem) => r.effective_from,
                },
                {
                  key: "to",
                  header: "To",
                  render: (r: AssignmentItem) => r.effective_to ?? "Open",
                },
              ]}
              rows={assignmentsQ.data ?? []}
              rowKey={(r) => r.id}
              isLoading={assignmentsQ.isLoading}
              emptyTitle="No standing assignments"
              emptyDescription="Assign a default shift, or leave employees on the company policy shift."
            />
          </div>
        )}

        {tab === "roster" && (
          <div className="space-y-4">
            {canEdit && (
              <Card>
                <form
                  className="grid gap-3 md:grid-cols-5"
                  onSubmit={(e) => {
                    e.preventDefault();
                    saveRoster.mutate();
                  }}
                >
                  <SearchableSelect
                    label="Employee"
                    required
                    value={rosterEmployeeId}
                    placeholder="Search employee"
                    options={(employeesQ.data ?? []).map((emp) => ({
                      id: emp.id,
                      label: `${emp.emp_code} — ${emp.first_name} ${emp.last_name}`,
                    }))}
                    onChange={setRosterEmployeeId}
                  />
                  <div className="flex flex-col gap-2">
                    <label
                      htmlFor="roster-shift"
                      className="text-[16px] leading-6 font-medium"
                    >
                      Shift
                    </label>
                    <select
                      id="roster-shift"
                      required
                      value={rosterShiftId}
                      onChange={(e) => setRosterShiftId(e.target.value)}
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
                    >
                      <option value="">Select shift</option>
                      {(shiftsQ.data ?? []).map((shift) => (
                        <option key={shift.id} value={shift.id}>
                          {shift.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <Input
                    label="Roster date"
                    type="date"
                    required
                    value={rosterDate}
                    onChange={(e) => setRosterDate(e.target.value)}
                  />
                  <label className="flex items-end gap-2 pb-2 text-[16px] leading-6">
                    <input
                      type="checkbox"
                      checked={rosterOff}
                      onChange={(e) => setRosterOff(e.target.checked)}
                    />
                    Weekly off
                  </label>
                  <div className="flex items-end">
                    <Button type="submit" loading={saveRoster.isPending}>
                      Save day
                    </Button>
                  </div>
                </form>
              </Card>
            )}
            <DataTable
              columns={[
                {
                  key: "date",
                  header: "Date",
                  render: (r: RosterItem) => r.roster_date,
                },
                {
                  key: "employee",
                  header: "Employee",
                  render: (r: RosterItem) =>
                    employeeLabel.get(r.employee_id) ?? r.employee_id,
                },
                {
                  key: "shift",
                  header: "Shift",
                  render: (r: RosterItem) =>
                    shiftLabel.get(r.shift_id) ?? r.shift_id,
                },
                {
                  key: "off",
                  header: "Weekly off",
                  render: (r: RosterItem) => (r.is_weekly_off ? "Yes" : "No"),
                },
              ]}
              rows={rosterQ.data ?? []}
              rowKey={(r) => r.id}
              isLoading={rosterQ.isLoading}
              emptyTitle="No roster days"
              emptyDescription="Roster overrides beat the standing assignment for that date."
            />
          </div>
        )}
      </div>

      <Drawer
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add Shift"
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            createShift.mutate();
          }}
        >
          <Input
            label="Name"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              label="Start"
              type="time"
              required
              value={startTime}
              onChange={(e) => setStartTime(e.target.value)}
            />
            <Input
              label="End"
              type="time"
              required
              value={endTime}
              onChange={(e) => setEndTime(e.target.value)}
            />
          </div>
          <label className="inline-flex items-center gap-2 text-[16px] leading-6">
            <input
              type="checkbox"
              checked={nightLabel}
              onChange={(e) => setNightLabel(e.target.checked)}
            />
            Label as night shift for payroll
          </label>
          <p className="karya-caption text-[var(--karya-text-muted)]">
            A shift that ends at or before its start time crosses midnight,
            including Evening 15:00–00:00.
          </p>
          <div className="flex justify-end gap-2 pt-3">
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={createShift.isPending}>
              Save Shift
            </Button>
          </div>
        </form>
      </Drawer>
    </AppShell>
  );
}
