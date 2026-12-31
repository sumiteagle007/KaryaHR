"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CalendarX,
  Coffee,
  FingerprintSimple,
  MapPinLine,
  Tray,
  UsersThree,
} from "@phosphor-icons/react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { formatLabel, formatRoleList } from "@/lib/format-label";
import { Button } from "@/components/ui/button";
import { IconBadge } from "@/components/ui/icon-badge";
import { StatusBadge } from "@/components/ui/badge";
import { useToast } from "@/components/ui/toast";

interface TodayAttendance {
  work_date: string;
  status: string;
  shift_name: string | null;
  first_in_utc: string | null;
  last_out_utc: string | null;
  last_punch_type: "in" | "out" | null;
  next_punch_type: "in" | "out";
  worked_mins: number;
}

interface BreakSession {
  id: string;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
  is_active: boolean;
}

interface BreakToday {
  work_date: string;
  break_count: number;
  total_seconds: number;
  active_break: BreakSession | null;
  sessions: BreakSession[];
}

function greetingForHour(hour: number): string {
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (
    parts
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase() ?? "")
      .join("") || "KH"
  );
}

function formatPunchTime(value: string | null, workDate?: string): string {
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

function formatDuration(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}m ${secs.toString().padStart(2, "0")}s`;
}

export function EmployeeHome() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const permSet = React.useMemo(() => new Set(me?.permissions ?? []), [me]);
  const linked = Boolean(me?.employee_id);
  const canPunch = linked && permSet.has("attendance.create");

  const todayQ = useQuery({
    queryKey: ["attendance", "today", me?.tenant_id],
    enabled: Boolean(token && linked && permSet.has("attendance.view")),
    queryFn: () => apiFetch<TodayAttendance>("/attendance/today", { token }),
  });

  const breaksQ = useQuery({
    queryKey: ["breaks", "today", me?.tenant_id],
    enabled: Boolean(token && linked && permSet.has("attendance.view")),
    queryFn: () => apiFetch<BreakToday>("/attendance/breaks/today", { token }),
    refetchInterval: 15000,
  });

  const breakMut = useMutation({
    mutationFn: () =>
      apiFetch(
        breaksQ.data?.active_break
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
        title: breaksQ.data?.active_break ? "Break ended" : "Break started",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "error",
        title: "Could not update break",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const punchMut = useMutation({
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
          // The API decides whether a missing location is allowed.
        }
      }
      return apiFetch("/attendance/punch", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          punch_type: punchType,
          source: "pwa",
          lat,
          lng,
          is_wfh: false,
        }),
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["attendance"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      pushToast({ tone: "success", title: "Attendance punch recorded" });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "error",
        title: "Could not record punch",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const hour = Number(
    new Intl.DateTimeFormat("en-GB", {
      hour: "numeric",
      hourCycle: "h23",
      timeZone: "Asia/Kolkata",
    }).format(new Date()),
  );
  const today = todayQ.data;
  const nextPunch = today?.next_punch_type ?? "in";
  const role =
    me?.role_codes.find((code) => code !== "employee") ?? me?.role_codes[0];

  const quickAccess = [
    {
      href: "/attendance",
      label: "Attendance",
      icon: FingerprintSimple,
      show: permSet.has("attendance.view"),
      domain: "time" as const,
    },
    {
      href: "/breaks",
      label: "Breaks",
      icon: Coffee,
      show: permSet.has("attendance.view"),
      domain: "absence" as const,
    },
    {
      href: "/leave?apply=1",
      label: "Apply Leave",
      icon: CalendarX,
      show: permSet.has("leave.view"),
      domain: "absence" as const,
    },
    {
      href: "/od",
      label: "On Duty",
      icon: MapPinLine,
      show: permSet.has("attendance.view"),
      domain: "time" as const,
    },
    {
      href: "/inbox",
      label: "Task Inbox",
      icon: Tray,
      show: permSet.has("leave.approve") || permSet.has("attendance.approve"),
      domain: "core" as const,
    },
    {
      href: "/employees",
      label: "Employees",
      icon: UsersThree,
      show:
        permSet.has("emp.view") &&
        Boolean(me?.role_codes.some((code) => code !== "employee")),
      domain: "core" as const,
    },
  ]
    .filter((item) => item.show)
    .slice(0, 8);

  return (
    <div className="space-y-4 md:space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-[var(--karya-brand-solid)] text-[16px] leading-6 font-semibold text-white">
          {initials(me?.full_name ?? "")}
        </div>
        <div className="min-w-0 flex-1">
          <h1 className="karya-page-title break-words">
            {greetingForHour(hour)}, {me?.full_name}
          </h1>
          <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            {me?.tenant_name}
          </p>
        </div>
        {role && <StatusBadge tone="info">{formatLabel(role)}</StatusBadge>}
        {me && me.role_codes.length > 1 && (
          <span className="sr-only">{formatRoleList(me.role_codes)}</span>
        )}
      </div>

      <section className="karya-glass-1 rounded-[var(--karya-radius-md)] p-4 md:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="karya-section-title">Today’s attendance</h2>
            <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              {linked
                ? `${today?.shift_name ?? "No shift assigned"} · ${formatLabel(today?.status ?? "not_punched")}`
                : "Punch and break controls appear after this login is linked to an employee profile."}
            </p>
          </div>
          {linked && today && (
            <StatusBadge
              tone={today.last_punch_type === "in" ? "success" : "neutral"}
            >
              {today.last_punch_type === "in"
                ? "Working"
                : formatLabel(today.status)}
            </StatusBadge>
          )}
        </div>

        {linked && permSet.has("attendance.view") ? (
          <div className="mt-4 grid gap-4 md:grid-cols-[1fr_auto] md:items-center">
            <div className="grid grid-cols-2 gap-3 text-[16px] leading-6">
              <p>
                <span className="karya-caption text-[var(--karya-text-muted)]">
                  Punch in
                </span>
                <span className="mt-1 block font-semibold tabular-nums">
                  {formatPunchTime(
                    today?.first_in_utc ?? null,
                    today?.work_date,
                  )}
                </span>
              </p>
              <p>
                <span className="karya-caption text-[var(--karya-text-muted)]">
                  Punch out
                </span>
                <span className="mt-1 block font-semibold tabular-nums">
                  {formatPunchTime(
                    today?.last_punch_type === "out"
                      ? today.last_out_utc
                      : null,
                    today?.work_date,
                  )}
                </span>
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {canPunch && (
                <Button
                  variant={nextPunch === "out" ? "destructive" : "primary"}
                  loading={punchMut.isPending}
                  onClick={() => punchMut.mutate(nextPunch)}
                >
                  {nextPunch === "out" ? "Punch Out" : "Punch In"}
                </Button>
              )}
              <Button
                variant={breaksQ.data?.active_break ? "destructive" : "outline"}
                loading={breakMut.isPending}
                onClick={() => breakMut.mutate()}
              >
                {breaksQ.data?.active_break ? "End Break" : "Start Break"}
              </Button>
            </div>
          </div>
        ) : null}

        {linked && breaksQ.data && (
          <p className="mt-3 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            {breaksQ.data.break_count} break
            {breaksQ.data.break_count === 1 ? "" : "s"} ·{" "}
            {formatDuration(breaksQ.data.total_seconds)} total
            {breaksQ.data.active_break ? " · break in progress" : ""}
          </p>
        )}
        {todayQ.isError && (
          <p className="karya-caption mt-2 text-[var(--karya-danger-fg)]">
            {todayQ.error instanceof ApiError
              ? todayQ.error.message
              : "Could not load today's attendance."}
          </p>
        )}
      </section>

      {quickAccess.length > 0 && (
        <section>
          <h2 className="karya-section-title">Quick access</h2>
          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {quickAccess.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className="karya-glass-1 flex min-h-16 items-center gap-3 rounded-[var(--karya-radius-md)] px-3 py-3 hover:border-[var(--karya-brand)]"
                >
                  <IconBadge domain={item.domain} size="nav">
                    <Icon size={16} weight="regular" aria-hidden="true" />
                  </IconBadge>
                  <span className="text-[16px] leading-6 font-medium">
                    {item.label}
                  </span>
                </Link>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
