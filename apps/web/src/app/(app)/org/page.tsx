"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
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
import { PageHeader } from "@/components/ui/page-header";
import { formatLabel } from "@/lib/format-label";

interface Branch {
  id: string;
  name: string;
  state_code: string;
  country_code: string;
  timezone: string;
  lat: string | number | null;
  lng: string | number | null;
  geofence_radius_m: number | null;
}

interface Department {
  id: string;
  name: string;
  code: string;
}

interface Designation {
  id: string;
  name: string;
  code: string;
}

interface PayGroup {
  id: string;
  name: string;
  pay_day_of_month: number;
  attendance_cutoff_start_day: number;
  attendance_cutoff_end_day: number;
  day_calc_basis: string;
}

interface OrgSettings {
  multi_entity_enabled: boolean;
  enable_grades: boolean;
  enable_cost_centers: boolean;
  enable_dotted_manager: boolean;
  enable_employee_categories: boolean;
}

export default function OrganizationPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const permissions = React.useMemo(() => new Set(me?.permissions ?? []), [me]);
  const canCreate = permissions.has("org.create");
  const canEdit = permissions.has("org.edit");
  const canDelete = permissions.has("org.delete");

  const [tab, setTab] = React.useState("branches");
  const [drawerOpen, setDrawerOpen] = React.useState(false);

  const [name, setName] = React.useState("");
  const [codeOrState, setCodeOrState] = React.useState("");
  const [dayBasis, setDayBasis] = React.useState<
    "calendar_days" | "fixed_30" | "working_days"
  >("calendar_days");
  const [lat, setLat] = React.useState("");
  const [lng, setLng] = React.useState("");
  const [radiusM, setRadiusM] = React.useState("100");
  const [locationBranch, setLocationBranch] = React.useState<Branch | null>(
    null,
  );
  const [locationError, setLocationError] = React.useState<string | null>(null);
  const [locating, setLocating] = React.useState(false);

  const branchesQ = useQuery({
    queryKey: ["org", "branches", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<Branch[]>("/org/branches", { token }),
  });
  const deptsQ = useQuery({
    queryKey: ["org", "departments", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<Department[]>("/org/departments", { token }),
  });
  const desigsQ = useQuery({
    queryKey: ["org", "designations", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<Designation[]>("/org/designations", { token }),
  });
  const payGroupsQ = useQuery({
    queryKey: ["org", "pay-groups", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<PayGroup[]>("/org/pay-groups", { token }),
  });
  const settingsQ = useQuery({
    queryKey: ["org", "settings", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<OrgSettings>("/org/settings", { token }),
  });

  const deleteMutation = useMutation({
    mutationFn: async (target: { path: string; label: string }) =>
      apiFetch(target.path, {
        method: "DELETE",
        token,
        idempotencyKey: generateId(),
      }),
    onSuccess: (_data, target) => {
      void queryClient.invalidateQueries({ queryKey: ["org"] });
      pushToast({ tone: "success", title: `${target.label} deleted` });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not delete organization record",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const confirmDelete = (path: string, label: string) => {
    if (
      !window.confirm(
        `Delete ${label}? This cannot be undone from this screen.`,
      )
    )
      return;
    deleteMutation.mutate({ path, label });
  };

  const locationMutation = useMutation({
    mutationFn: async () => {
      if (!locationBranch) throw new Error("Choose a branch first.");
      return apiFetch(`/org/branches/${locationBranch.id}/location`, {
        method: "PATCH",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          lat: Number(lat),
          lng: Number(lng),
          geofence_radius_m: Number(radiusM),
        }),
      });
    },
    onSuccess: () => {
      setLocationBranch(null);
      setLat("");
      setLng("");
      setRadiusM("100");
      setLocationError(null);
      void queryClient.invalidateQueries({ queryKey: ["org"] });
      pushToast({ tone: "success", title: "Office location saved" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not save office location",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      if (tab === "branches") {
        return apiFetch("/org/branches", {
          method: "POST",
          token,
          idempotencyKey: generateId(),
          body: JSON.stringify({
            name,
            state_code: codeOrState,
            lat: Number(lat),
            lng: Number(lng),
            geofence_radius_m: Number(radiusM),
          }),
        });
      }
      if (tab === "departments") {
        return apiFetch("/org/departments", {
          method: "POST",
          token,
          idempotencyKey: generateId(),
          body: JSON.stringify({ name, code: codeOrState }),
        });
      }
      if (tab === "designations") {
        return apiFetch("/org/designations", {
          method: "POST",
          token,
          idempotencyKey: generateId(),
          body: JSON.stringify({ name, code: codeOrState }),
        });
      }
      return apiFetch("/org/pay-groups", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({ name, day_calc_basis: dayBasis }),
      });
    },
    onSuccess: () => {
      setDrawerOpen(false);
      setName("");
      setCodeOrState("");
      setLat("");
      setLng("");
      setRadiusM("100");
      setLocationError(null);
      void queryClient.invalidateQueries({ queryKey: ["org"] });
      pushToast({ tone: "success", title: "Organization record saved" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not save organization record",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const toggleSetting = useMutation({
    mutationFn: (patch: Partial<OrgSettings>) =>
      apiFetch<OrgSettings>("/org/settings", {
        method: "PATCH",
        token,
        body: JSON.stringify(patch),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["org", "settings"] });
      pushToast({ tone: "success", title: "Organization setting updated" });
    },
  });

  const branchCols: DataColumn<Branch>[] = [
    {
      key: "name",
      header: "Branch Name",
      sortable: true,
      sortValue: (r) => r.name,
      render: (r) => r.name,
    },
    {
      key: "location",
      header: "Punch location",
      render: (r) =>
        r.lat != null && r.lng != null && r.geofence_radius_m != null ? (
          <span className="font-mono karya-caption">
            {Number(r.lat).toFixed(6)}, {Number(r.lng).toFixed(6)} ·{" "}
            {r.geofence_radius_m} m
          </span>
        ) : (
          <StatusBadge tone="warning">Location not set</StatusBadge>
        ),
    },
    {
      key: "location_action",
      header: "",
      render: (r) => (
        <div className="flex flex-wrap gap-2">
          {canEdit ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setLocationBranch(r);
                setLat(r.lat != null ? String(r.lat) : "");
                setLng(r.lng != null ? String(r.lng) : "");
                setRadiusM(
                  r.geofence_radius_m != null
                    ? String(r.geofence_radius_m)
                    : "100",
                );
                setLocationError(null);
              }}
            >
              {r.lat != null && r.lng != null
                ? "Update location"
                : "Set location"}
            </Button>
          ) : null}
          {canDelete ? (
            <Button
              size="sm"
              variant="destructive"
              onClick={() => confirmDelete(`/org/branches/${r.id}`, r.name)}
            >
              Delete
            </Button>
          ) : null}
        </div>
      ),
    },
    {
      key: "state",
      header: "State",
      sortable: true,
      sortValue: (r) => r.state_code,
      render: (r) => (
        <span className="font-mono karya-caption">{r.state_code}</span>
      ),
    },
    { key: "country", header: "Country", render: (r) => r.country_code },
    { key: "tz", header: "Timezone", render: (r) => r.timezone },
  ];

  const deptCols: DataColumn<Department>[] = [
    {
      key: "name",
      header: "Department",
      sortable: true,
      sortValue: (r) => r.name,
      render: (r) => r.name,
    },
    {
      key: "code",
      header: "Code",
      render: (r) => <span className="font-mono karya-caption">{r.code}</span>,
    },
    ...(canDelete
      ? [
          {
            key: "delete",
            header: "",
            render: (r: Department) => (
              <Button
                size="sm"
                variant="destructive"
                onClick={() =>
                  confirmDelete(`/org/departments/${r.id}`, r.name)
                }
              >
                Delete
              </Button>
            ),
          } satisfies DataColumn<Department>,
        ]
      : []),
  ];

  const desigCols: DataColumn<Designation>[] = [
    {
      key: "name",
      header: "Designation",
      sortable: true,
      sortValue: (r) => r.name,
      render: (r) => r.name,
    },
    {
      key: "code",
      header: "Code",
      render: (r) => <span className="font-mono karya-caption">{r.code}</span>,
    },
    ...(canDelete
      ? [
          {
            key: "delete",
            header: "",
            render: (r: Designation) => (
              <Button
                size="sm"
                variant="destructive"
                onClick={() =>
                  confirmDelete(`/org/designations/${r.id}`, r.name)
                }
              >
                Delete
              </Button>
            ),
          } satisfies DataColumn<Designation>,
        ]
      : []),
  ];

  const pgCols: DataColumn<PayGroup>[] = [
    { key: "name", header: "Pay Group", render: (r) => r.name },
    {
      key: "cutoff",
      header: "Cutoff Window",
      render: (r) =>
        `Day ${r.attendance_cutoff_start_day}–${r.attendance_cutoff_end_day}`,
    },
    {
      key: "basis",
      header: "Day Basis",
      render: (r) => (
        <StatusBadge tone="info">{formatLabel(r.day_calc_basis)}</StatusBadge>
      ),
    },
    ...(canDelete
      ? [
          {
            key: "delete",
            header: "",
            render: (r: PayGroup) => (
              <Button
                size="sm"
                variant="destructive"
                onClick={() => confirmDelete(`/org/pay-groups/${r.id}`, r.name)}
              >
                Delete
              </Button>
            ),
          } satisfies DataColumn<PayGroup>,
        ]
      : []),
  ];

  return (
    <AppShell>
      <div className="min-w-0 space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <PageHeader
            title="Organization"
            description="Branches, departments, designations, and pay groups for this workspace."
          />
          {tab !== "settings" && canCreate && (
            <Button onClick={() => setDrawerOpen(true)}>
              <Plus className="h-4 w-4" aria-hidden="true" />
              Add{" "}
              {tab === "branches"
                ? "Branch"
                : tab === "departments"
                  ? "Department"
                  : tab === "designations"
                    ? "Designation"
                    : "Pay Group"}
            </Button>
          )}
        </div>

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            {
              id: "branches",
              label: "Branches",
              count: branchesQ.data?.length,
            },
            {
              id: "departments",
              label: "Departments",
              count: deptsQ.data?.length,
            },
            {
              id: "designations",
              label: "Designations",
              count: desigsQ.data?.length,
            },
            {
              id: "pay_groups",
              label: "Pay Groups",
              count: payGroupsQ.data?.length,
            },
            { id: "settings", label: "Optional Toggles" },
          ]}
        />

        {tab === "branches" && (
          <DataTable
            columns={branchCols}
            rows={branchesQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={branchesQ.isLoading}
            emptyTitle="No branches added yet"
            emptyDescription="Add your first branch with its state code and office coordinates. Punch in and punch out are allowed within the saved radius."
            emptyAction={
              canCreate ? (
                <Button onClick={() => setDrawerOpen(true)}>Add Branch</Button>
              ) : undefined
            }
          />
        )}

        {tab === "departments" && (
          <DataTable
            columns={deptCols}
            rows={deptsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={deptsQ.isLoading}
            emptyTitle="No departments added yet"
            emptyDescription="Create departments to organize reporting teams and policy overrides."
            emptyAction={
              canCreate ? (
                <Button onClick={() => setDrawerOpen(true)}>
                  Add Department
                </Button>
              ) : undefined
            }
          />
        )}

        {tab === "designations" && (
          <DataTable
            columns={desigCols}
            rows={desigsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={desigsQ.isLoading}
            emptyTitle="No designations added yet"
            emptyDescription="Define job titles before importing or creating employees."
            emptyAction={
              canCreate ? (
                <Button onClick={() => setDrawerOpen(true)}>
                  Add Designation
                </Button>
              ) : undefined
            }
          />
        )}

        {tab === "pay_groups" && (
          <DataTable
            columns={pgCols}
            rows={payGroupsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={payGroupsQ.isLoading}
            emptyTitle="No pay groups configured"
            emptyDescription="Create pay groups for different cutoffs (e.g., 1st–31st Salaried vs. 25th–24th Contract)."
            emptyAction={
              canCreate ? (
                <Button onClick={() => setDrawerOpen(true)}>
                  Add Pay Group
                </Button>
              ) : undefined
            }
          />
        )}

        {tab === "settings" && settingsQ.data && (
          <Card>
            <h2 className="text-[16px] font-semibold">
              Optional Organizational Dimensions
            </h2>
            <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              Keep your workspace lean on Day 1, and unlock extra hierarchy
              fields as you scale.
            </p>
            <div className="mt-4 divide-y divide-[var(--karya-border-default)]">
              {(
                [
                  [
                    "enable_grades",
                    "Grades / Bands",
                    "Enable job grades for leave and expense limits",
                  ],
                  [
                    "enable_cost_centers",
                    "Cost Centers",
                    "Enable project/department payroll JV grouping",
                  ],
                  [
                    "enable_dotted_manager",
                    "Dotted-Line Manager",
                    "Track matrix / project reporting managers",
                  ],
                  [
                    "enable_employee_categories",
                    "Employee Categories",
                    "Classify Office, Field Sales, and Shift workers",
                  ],
                ] as const
              ).map(([key, title, desc]) => (
                <div
                  key={key}
                  className="flex items-center justify-between py-3"
                >
                  <div>
                    <p className="text-[16px] leading-6 font-medium">{title}</p>
                    <p className="karya-caption text-[var(--karya-text-secondary)]">
                      {desc}
                    </p>
                  </div>
                  <input
                    type="checkbox"
                    aria-label={title}
                    checked={settingsQ.data[key]}
                    onChange={(e) =>
                      toggleSetting.mutate({ [key]: e.target.checked })
                    }
                    className="h-5 w-5 accent-[var(--karya-brand)]"
                  />
                </div>
              ))}
            </div>
          </Card>
        )}
      </div>

      <Drawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        title={`Add ${tab === "branches" ? "Branch" : tab === "departments" ? "Department" : tab === "designations" ? "Designation" : "Pay Group"}`}
      >
        <form
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim() || name.trim().length < 2) {
              setLocationError("Enter a name of at least 2 characters.");
              return;
            }
            if (tab !== "pay_groups" && !codeOrState.trim()) {
              setLocationError(
                tab === "branches" ? "Enter the state code." : "Enter a code.",
              );
              return;
            }
            if (tab === "branches") {
              const problem = locationProblem(lat, lng, radiusM);
              if (problem) {
                setLocationError(problem);
                return;
              }
            }
            setLocationError(null);
            createMutation.mutate();
          }}
          className="space-y-4"
        >
          <Input
            label="Name"
            required
            placeholder={
              tab === "branches"
                ? "Mumbai HQ"
                : tab === "departments"
                  ? "Engineering"
                  : "Software Engineer"
            }
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          {locationError && tab !== "branches" ? (
            <p
              role="alert"
              className="karya-caption text-[var(--karya-danger-fg)]"
            >
              {locationError}
            </p>
          ) : null}
          {tab !== "pay_groups" ? (
            <Input
              label={
                tab === "branches" ? "State Code (e.g. MH, KA, TN)" : "Code"
              }
              required
              placeholder={tab === "branches" ? "MH" : "ENG"}
              value={codeOrState}
              onChange={(e) => setCodeOrState(e.target.value)}
            />
          ) : null}
          {tab === "branches" ? (
            <BranchLocationFields
              lat={lat}
              lng={lng}
              radiusM={radiusM}
              locating={locating}
              error={locationError}
              onLat={setLat}
              onLng={setLng}
              onRadius={setRadiusM}
              onUseCurrentLocation={() =>
                void fillCurrentLocation(
                  setLat,
                  setLng,
                  setLocationError,
                  setLocating,
                )
              }
            />
          ) : null}
          {tab === "pay_groups" ? (
            <div className="flex flex-col gap-2">
              <label
                htmlFor="day_calc_basis"
                className="text-[16px] leading-6 font-medium"
              >
                Daily Rate Denominator
              </label>
              <select
                id="day_calc_basis"
                value={dayBasis}
                onChange={(e) =>
                  setDayBasis(
                    e.target.value as
                      "calendar_days" | "fixed_30" | "working_days",
                  )
                }
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-3 text-[16px] leading-6"
              >
                <option value="calendar_days">
                  Calendar Days (28/29/30/31)
                </option>
                <option value="fixed_30">Fixed 30 Days</option>
                <option value="working_days">
                  Working Days (Excl. Weekly Offs)
                </option>
              </select>
            </div>
          ) : null}
          <div className="flex justify-end gap-2 pt-4">
            <Button
              type="button"
              variant="outline"
              onClick={() => setDrawerOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" loading={createMutation.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Drawer>

      <Drawer
        open={locationBranch !== null}
        onClose={() => setLocationBranch(null)}
        title={
          locationBranch
            ? `Office location · ${locationBranch.name}`
            : "Office location"
        }
      >
        <form
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            const problem = locationProblem(lat, lng, radiusM);
            if (problem) {
              setLocationError(problem);
              return;
            }
            setLocationError(null);
            locationMutation.mutate();
          }}
          className="space-y-4"
        >
          <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            Save the office coordinates and punch radius. Employees can punch in
            and punch out only within this distance, unless the punch is marked
            work from home.
          </p>
          <BranchLocationFields
            lat={lat}
            lng={lng}
            radiusM={radiusM}
            locating={locating}
            error={locationError}
            onLat={setLat}
            onLng={setLng}
            onRadius={setRadiusM}
            onUseCurrentLocation={() =>
              void fillCurrentLocation(
                setLat,
                setLng,
                setLocationError,
                setLocating,
              )
            }
          />
          <div className="flex justify-end gap-2 pt-4">
            <Button
              type="button"
              variant="outline"
              onClick={() => setLocationBranch(null)}
            >
              Cancel
            </Button>
            <Button type="submit" loading={locationMutation.isPending}>
              Save location
            </Button>
          </div>
        </form>
      </Drawer>
    </AppShell>
  );
}

function locationProblem(
  lat: string,
  lng: string,
  radiusM: string,
): string | null {
  const latN = Number(lat);
  const lngN = Number(lng);
  const radiusN = Number(radiusM);
  if (!lat.trim() || !lng.trim() || Number.isNaN(latN) || Number.isNaN(lngN)) {
    return "Enter the office latitude and longitude.";
  }
  if (latN < -90 || latN > 90 || lngN < -180 || lngN > 180) {
    return "Latitude must be between -90 and 90, and longitude between -180 and 180.";
  }
  if (!Number.isInteger(radiusN) || radiusN < 10 || radiusN > 50000) {
    return "Punch radius must be a whole number of metres from 10 to 50000.";
  }
  return null;
}

async function fillCurrentLocation(
  setLat: (value: string) => void,
  setLng: (value: string) => void,
  setError: (value: string | null) => void,
  setLocating: (value: boolean) => void,
) {
  if (!("geolocation" in navigator)) {
    setError(
      "This browser cannot read the current location. Enter the coordinates manually.",
    );
    return;
  }
  setLocating(true);
  setError(null);
  try {
    const pos = await new Promise<GeolocationPosition>((resolve, reject) =>
      navigator.geolocation.getCurrentPosition(resolve, reject, {
        enableHighAccuracy: true,
        timeout: 10000,
      }),
    );
    setLat(pos.coords.latitude.toFixed(6));
    setLng(pos.coords.longitude.toFixed(6));
  } catch {
    setError(
      "Location permission was denied or timed out. Enter the coordinates manually.",
    );
  } finally {
    setLocating(false);
  }
}

function BranchLocationFields({
  lat,
  lng,
  radiusM,
  locating,
  error,
  onLat,
  onLng,
  onRadius,
  onUseCurrentLocation,
}: {
  lat: string;
  lng: string;
  radiusM: string;
  locating: boolean;
  error: string | null;
  onLat: (value: string) => void;
  onLng: (value: string) => void;
  onRadius: (value: string) => void;
  onUseCurrentLocation: () => void;
}) {
  return (
    <div className="space-y-3 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3">
      <div>
        <p className="text-[16px] leading-6 font-medium">Office coordinates</p>
        <p className="karya-caption text-[var(--karya-text-muted)]">
          Required for punch in and punch out. The default radius is 100 metres.
        </p>
      </div>
      <Button
        type="button"
        variant="outline"
        loading={locating}
        onClick={onUseCurrentLocation}
      >
        Use current location
      </Button>
      <Input
        label="Latitude"
        required
        inputMode="decimal"
        placeholder="Example: 12.971599"
        value={lat}
        onChange={(e) => onLat(e.target.value)}
      />
      <Input
        label="Longitude"
        required
        inputMode="decimal"
        placeholder="Example: 77.594566"
        value={lng}
        onChange={(e) => onLng(e.target.value)}
      />
      <Input
        label="Punch radius (metres)"
        required
        inputMode="numeric"
        value={radiusM}
        onChange={(e) => onRadius(e.target.value)}
        helperText="Office punches are accepted inside this distance from the saved point."
      />
      {error ? (
        <p role="alert" className="karya-caption text-[var(--karya-danger-fg)]">
          {error}
        </p>
      ) : null}
    </div>
  );
}
