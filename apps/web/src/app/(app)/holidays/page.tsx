"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileSpreadsheet, Plus } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";

interface HolidayItem {
  id: string;
  branch_id: string | null;
  branch_name: string | null;
  holiday_date: string;
  name: string;
  is_optional: boolean;
}

interface BranchOption {
  id: string;
  name: string;
}

interface HolidayPreview {
  total_rows: number;
  valid_count: number;
  error_count: number;
  errors: { row_number: number; field: string; message: string }[];
  valid_rows: {
    holiday_date: string;
    name: string;
    branch_id: string | null;
    branch_name: string | null;
    is_optional: boolean;
  }[];
}

const selectClass =
  "h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6";

export default function HolidaysPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const currentYear = new Date().getFullYear();
  const [year, setYear] = React.useState(currentYear);
  const [optionalOnly, setOptionalOnly] = React.useState(false);
  const [addOpen, setAddOpen] = React.useState(false);
  const [importOpen, setImportOpen] = React.useState(false);
  const [holidayDate, setHolidayDate] = React.useState("");
  const [holidayName, setHolidayName] = React.useState("");
  const [branchId, setBranchId] = React.useState("");
  const [isOptional, setIsOptional] = React.useState(false);
  const [preview, setPreview] = React.useState<HolidayPreview | null>(null);
  const [uploadName, setUploadName] = React.useState<string | null>(null);
  const [uploading, setUploading] = React.useState(false);
  const canEdit = Boolean(me?.permissions.includes("attendance.edit"));

  React.useEffect(() => {
    setOptionalOnly(
      new URLSearchParams(window.location.search).get("optional") === "1",
    );
  }, []);

  const holidaysQ = useQuery({
    queryKey: ["attendance", "holidays", me?.tenant_id, year],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<HolidayItem[]>(`/attendance/holidays?year=${year}`, { token }),
  });
  const branchesQ = useQuery({
    queryKey: ["org", "branches", me?.tenant_id],
    enabled: Boolean(token) && canEdit,
    queryFn: () => apiFetch<BranchOption[]>("/org/branches", { token }),
  });

  const holidays = [...(holidaysQ.data ?? [])]
    .filter((holiday) => !optionalOnly || holiday.is_optional)
    .sort((a, b) => a.holiday_date.localeCompare(b.holiday_date));

  const refreshHolidays = async (nextYear?: number) => {
    if (nextYear) setYear(nextYear);
    await queryClient.invalidateQueries({
      queryKey: ["attendance", "holidays"],
    });
  };

  const createHoliday = useMutation({
    mutationFn: () =>
      apiFetch<HolidayItem>("/attendance/holidays", {
        method: "POST",
        token,
        body: JSON.stringify({
          holiday_date: holidayDate,
          name: holidayName.trim(),
          branch_id: branchId || null,
          is_optional: isOptional,
        }),
      }),
    onSuccess: async (created) => {
      setHolidayDate("");
      setHolidayName("");
      setBranchId("");
      setIsOptional(false);
      setAddOpen(false);
      await refreshHolidays(Number(created.holiday_date.slice(0, 4)));
      pushToast({
        tone: "success",
        title: `${created.name} added to the holiday list`,
      });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title:
          err instanceof ApiError ? err.message : "Could not add the holiday",
      });
    },
  });

  const commitImport = useMutation({
    mutationFn: () =>
      apiFetch<{ imported_count: number }>(
        "/attendance/holidays/import/commit",
        {
          method: "POST",
          token,
          body: JSON.stringify({ rows: preview?.valid_rows ?? [] }),
        },
      ),
    onSuccess: async (res) => {
      const firstDate = preview?.valid_rows[0]?.holiday_date;
      setImportOpen(false);
      setPreview(null);
      await refreshHolidays(
        firstDate ? Number(firstDate.slice(0, 4)) : undefined,
      );
      pushToast({
        tone: "success",
        title: `Added ${res.imported_count} ${res.imported_count === 1 ? "holiday" : "holidays"}`,
      });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title:
          err instanceof ApiError
            ? err.message
            : "Could not save the holiday list",
      });
    },
  });

  const downloadTemplate = async (format: "xlsx" | "csv") => {
    if (!token) return;
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    const res = await fetch(
      `${base}/attendance/holidays/import/template?format=${format}`,
      {
        headers: { Authorization: `Bearer ${token}` },
      },
    );
    if (!res.ok) {
      pushToast({
        tone: "error",
        title: "Could not download the holiday template",
      });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download =
      format === "csv"
        ? "karyahr_holiday_list.csv"
        : "karyahr_holiday_list.xlsx";
    link.click();
    URL.revokeObjectURL(url);
  };

  const uploadFile = async (file: File) => {
    if (!token) return;
    setUploading(true);
    setPreview(null);
    setUploadName(file.name);
    const form = new FormData();
    form.append("file", file);
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    try {
      const res = await fetch(`${base}/attendance/holidays/import/preview`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      const body = (await res.json()) as HolidayPreview & { message?: string };
      if (!res.ok) {
        pushToast({
          tone: "error",
          title: body.message ?? "Could not read the holiday file",
        });
        return;
      }
      setPreview(body);
    } catch {
      pushToast({ tone: "error", title: "Could not read the holiday file" });
    } finally {
      setUploading(false);
    }
  };

  return (
    <AppShell>
      <div className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <PageHeader
            title={optionalOnly ? "Optional Holiday" : "Holiday List"}
            description={`Company and branch holidays for ${year}.`}
          />
          <div className="flex flex-wrap items-center gap-2">
            <label
              className="text-[16px] leading-6 font-medium"
              htmlFor="holiday-year"
            >
              Year
            </label>
            <select
              id="holiday-year"
              value={year}
              onChange={(event) => setYear(Number(event.target.value))}
              className={selectClass}
            >
              {[currentYear - 1, currentYear, currentYear + 1].map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
            {canEdit && (
              <>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setAddOpen(true)}
                >
                  <span className="inline-flex items-center gap-2">
                    <Plus className="h-4 w-4" /> Add holiday
                  </span>
                </Button>
                <Button type="button" onClick={() => setImportOpen(true)}>
                  <span className="inline-flex items-center gap-2">
                    <FileSpreadsheet className="h-4 w-4" /> Upload list
                  </span>
                </Button>
              </>
            )}
          </div>
        </div>

        <Card>
          {holidaysQ.isLoading ? (
            <p className="text-[16px] leading-6 text-[var(--karya-text-muted)]">
              Loading holidays…
            </p>
          ) : holidaysQ.isError ? (
            <p className="text-[16px] leading-6 text-[var(--karya-danger-fg)]">
              {holidaysQ.error instanceof ApiError
                ? holidaysQ.error.message
                : "Could not load holidays."}
            </p>
          ) : holidays.length === 0 ? (
            <EmptyState
              title="No holidays yet"
              description={`No holidays have been added for ${year}.`}
            />
          ) : (
            <div className="space-y-6">
              {Object.entries(
                holidays.reduce<Record<string, typeof holidays>>(
                  (groups, holiday) => {
                    const month = new Intl.DateTimeFormat("en-IN", {
                      month: "long",
                      year: "numeric",
                      timeZone: "Asia/Kolkata",
                    }).format(
                      new Date(`${holiday.holiday_date}T00:00:00+05:30`),
                    );
                    groups[month] = [...(groups[month] ?? []), holiday];
                    return groups;
                  },
                  {},
                ),
              ).map(([month, items]) => (
                <section key={month}>
                  <h2 className="karya-section-title">{month}</h2>
                  <ul className="mt-2 divide-y divide-[var(--karya-border-default)]">
                    {items.map((holiday) => {
                      const upcoming =
                        holiday.holiday_date >=
                        new Intl.DateTimeFormat("en-CA", {
                          timeZone: "Asia/Kolkata",
                        }).format(new Date());
                      return (
                        <li
                          key={holiday.id}
                          className="flex items-center justify-between gap-3 py-3"
                        >
                          <div>
                            <p className="text-[16px] leading-6 font-medium">
                              {holiday.name}
                            </p>
                            <p className="karya-caption text-[var(--karya-text-secondary)]">
                              {holiday.holiday_date}
                              {" · "}
                              {holiday.branch_name ?? "All branches"}
                            </p>
                          </div>
                          <div className="flex gap-2">
                            {upcoming && (
                              <StatusBadge tone="info">Upcoming</StatusBadge>
                            )}
                            <StatusBadge
                              tone={holiday.is_optional ? "warning" : "neutral"}
                            >
                              {holiday.is_optional ? "Optional" : "Mandatory"}
                            </StatusBadge>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ))}
            </div>
          )}
        </Card>
      </div>

      <Drawer
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add a holiday"
        description="Leave the branch blank when the holiday applies to every office."
      >
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            createHoliday.mutate();
          }}
        >
          <Input
            label="Date"
            type="date"
            required
            value={holidayDate}
            onChange={(event) => setHolidayDate(event.target.value)}
          />
          <Input
            label="Holiday name"
            required
            minLength={2}
            maxLength={150}
            value={holidayName}
            onChange={(event) => setHolidayName(event.target.value)}
            placeholder="Republic Day"
          />
          <div className="flex flex-col gap-2">
            <label
              htmlFor="holiday-branch"
              className="text-[16px] leading-6 font-medium"
            >
              Branch
            </label>
            <select
              id="holiday-branch"
              value={branchId}
              onChange={(event) => setBranchId(event.target.value)}
              className={selectClass}
            >
              <option value="">All branches</option>
              {(branchesQ.data ?? []).map((branch) => (
                <option key={branch.id} value={branch.id}>
                  {branch.name}
                </option>
              ))}
            </select>
          </div>
          <label className="flex items-center gap-2 text-[16px] leading-6">
            <input
              type="checkbox"
              checked={isOptional}
              onChange={(event) => setIsOptional(event.target.checked)}
            />
            Optional holiday
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setAddOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" loading={createHoliday.isPending}>
              Save holiday
            </Button>
          </div>
        </form>
      </Drawer>

      <Drawer
        open={importOpen}
        onClose={() => {
          setImportOpen(false);
          setPreview(null);
          setUploadName(null);
        }}
        title="Upload holiday list"
        description="Download the template, fill one row per holiday, then review the file before saving."
        width="lg"
      >
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => void downloadTemplate("xlsx")}
            >
              <span className="inline-flex items-center gap-2">
                <Download className="h-4 w-4" /> Excel template
              </span>
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => void downloadTemplate("csv")}
            >
              <span className="inline-flex items-center gap-2">
                <Download className="h-4 w-4" /> CSV template
              </span>
            </Button>
          </div>
          <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            Use columns holiday_date, name, branch_name, and is_optional. Leave
            branch_name blank for every office. Match branch_name to a branch
            already created under Organization.
          </p>
          <input
            type="file"
            accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            aria-label="Upload holiday list"
            disabled={uploading}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void uploadFile(file);
              event.currentTarget.value = "";
            }}
            className="block w-full rounded-[var(--karya-radius-sm)] border border-dashed border-[var(--karya-border-strong)] p-4 text-[16px] leading-6"
          />
          {uploadName && (
            <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              Selected file: {uploadName}
            </p>
          )}
          {uploading && (
            <p className="text-[16px] leading-6 text-[var(--karya-text-muted)]">
              Checking the file…
            </p>
          )}
          {preview && (
            <div className="space-y-3">
              <div className="flex gap-3 text-[16px] leading-6">
                <StatusBadge tone="success">
                  Ready: {preview.valid_count}
                </StatusBadge>
                <StatusBadge
                  tone={preview.error_count > 0 ? "danger" : "neutral"}
                >
                  Errors: {preview.error_count}
                </StatusBadge>
              </div>
              {preview.errors.length > 0 && (
                <ul className="max-h-48 space-y-1 overflow-y-auto rounded bg-[var(--karya-danger-bg)] p-3 karya-caption text-[var(--karya-danger-fg)]">
                  {preview.errors.map((error, index) => (
                    <li key={`${error.row_number}-${error.field}-${index}`}>
                      Row {error.row_number} ({error.field}): {error.message}
                    </li>
                  ))}
                </ul>
              )}
              <div className="flex justify-end">
                <Button
                  type="button"
                  disabled={
                    preview.valid_count === 0 || preview.error_count > 0
                  }
                  loading={commitImport.isPending}
                  onClick={() => commitImport.mutate()}
                >
                  Save {preview.valid_count}{" "}
                  {preview.valid_count === 1 ? "holiday" : "holidays"}
                </Button>
              </div>
            </div>
          )}
        </div>
      </Drawer>
    </AppShell>
  );
}
