"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface OnDutyRow {
  id: string;
  work_date: string;
  start_at: string;
  end_at: string;
  approval_status: string;
  reason: string;
}

const statusTone: Record<string, BadgeTone> = {
  pending: "warning",
  approved: "success",
  rejected: "danger",
};

function localIsoDate(value = new Date()): string {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function formatClock(value: string): string {
  return new Intl.DateTimeFormat("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Asia/Kolkata",
  }).format(new Date(value));
}

export default function OnDutyPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const historyRef = React.useRef<HTMLDivElement>(null);

  const [workDate, setWorkDate] = React.useState(localIsoDate());
  const [startTime, setStartTime] = React.useState("09:30");
  const [endTime, setEndTime] = React.useState("18:30");
  const [reason, setReason] = React.useState("");

  React.useEffect(() => {
    if (new URLSearchParams(window.location.search).get("view") === "history") {
      historyRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    }
  }, []);

  const odQ = useQuery({
    queryKey: ["attendance", "od", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<OnDutyRow[]>("/attendance/od", { token }),
  });

  const submitMut = useMutation({
    mutationFn: () =>
      apiFetch<OnDutyRow>("/attendance/od", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          work_date: workDate,
          start_at: `${workDate}T${startTime}:00+05:30`,
          end_at: `${workDate}T${endTime}:00+05:30`,
          reason,
        }),
      }),
    onSuccess: () => {
      setReason("");
      void queryClient.invalidateQueries({ queryKey: ["attendance", "od"] });
      void queryClient.invalidateQueries({ queryKey: ["inbox"] });
      pushToast({ tone: "success", title: "OD request sent to your manager." });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "error",
        title: "Could not submit OD",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const canSubmit =
    Boolean(me?.employee_id) &&
    (me?.permissions ?? []).includes("attendance.create");

  return (
    <AppShell>
      <div className="space-y-4">
        <PageHeader
          title="On Duty"
          description="Request OD when you are working away from the office. Your manager approves it from the task inbox."
        />

        {canSubmit && (
          <Card>
            <h2 className="text-[16px] font-semibold">OD request</h2>
            <form
              className="mt-4 grid gap-3 sm:grid-cols-2"
              onSubmit={(event) => {
                event.preventDefault();
                submitMut.mutate();
              }}
            >
              <Input
                label="Work date"
                type="date"
                value={workDate}
                onChange={(e) => setWorkDate(e.target.value)}
                required
              />
              <Input
                label="Reason"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                required
                minLength={3}
              />
              <Input
                label="Start time"
                type="time"
                value={startTime}
                onChange={(e) => setStartTime(e.target.value)}
                required
              />
              <Input
                label="End time"
                type="time"
                value={endTime}
                onChange={(e) => setEndTime(e.target.value)}
                required
              />
              <div className="sm:col-span-2">
                <Button type="submit" loading={submitMut.isPending}>
                  Submit OD
                </Button>
              </div>
            </form>
          </Card>
        )}

        <div ref={historyRef}>
          <Card>
            <h2 className="text-[16px] font-semibold">OD Log History</h2>
            {odQ.isLoading && (
              <p className="mt-3 text-[16px] leading-6 text-[var(--karya-text-muted)]">
                Loading OD history…
              </p>
            )}
            {odQ.isError && (
              <p className="mt-3 text-[16px] leading-6 text-[var(--karya-danger-fg)]">
                {odQ.error instanceof ApiError
                  ? odQ.error.message
                  : "Could not load OD history."}
              </p>
            )}
            {!odQ.isLoading &&
              !odQ.isError &&
              (odQ.data ?? []).length === 0 && (
                <p className="mt-3 text-[16px] leading-6 text-[var(--karya-text-muted)]">
                  No OD requests yet.
                </p>
              )}
            <div className="mt-3 divide-y divide-[var(--karya-border-default)]">
              {(odQ.data ?? []).map((row) => (
                <div
                  key={row.id}
                  className="flex flex-wrap items-start justify-between gap-2 py-3"
                >
                  <div>
                    <p className="text-[16px] leading-6 font-medium">
                      {row.work_date}
                    </p>
                    <p className="karya-caption text-[var(--karya-text-secondary)]">
                      {formatClock(row.start_at)} – {formatClock(row.end_at)}
                    </p>
                    <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                      {row.reason}
                    </p>
                  </div>
                  <StatusBadge
                    tone={statusTone[row.approval_status] ?? "neutral"}
                  >
                    {formatLabel(row.approval_status)}
                  </StatusBadge>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </AppShell>
  );
}
