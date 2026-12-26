"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery, useQueryClient, useMutation } from "@tanstack/react-query";
import {
  Bell,
  CalendarX,
  ChartLineUp,
  Coffee,
  DotsThree,
  FingerprintSimple,
  House,
  List,
  MagnifyingGlass,
  Moon,
  SignOut,
  Sparkle,
  Sun,
  X,
} from "@phosphor-icons/react";
import { apiFetch } from "@/lib/api-client";
import { readAccessTokenType, useAuth } from "@/lib/auth-context";
import { Sidebar } from "@/components/layout/sidebar";
import { MobileMenu } from "@/components/layout/mobile-menu";
import { KaryaLogo } from "@/components/brand/logo";
import { CommandPalette } from "@/components/layout/command-palette";
import { CopilotDrawer } from "@/components/layout/copilot-drawer";
import { navLabelForPath } from "@/config/navigation";
import { formatRoleList } from "@/lib/format-label";

interface NotificationFeed {
  items: Array<{
    id: string;
    title: string;
    body: string;
    read_at: string | null;
    created_at: string;
  }>;
  unread_count: number;
}

interface TodayAttendance {
  last_punch_type: "in" | "out" | null;
  shift_name: string | null;
}

interface BreakToday {
  active_break: { started_at: string } | null;
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { token, me, isLoading, logout, switchWorkspace, switchAccount } = useAuth();
  const [collapsed, setCollapsed] = React.useState(false);
  const [paletteOpen, setPaletteOpen] = React.useState(false);
  const [copilotOpen, setCopilotOpen] = React.useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = React.useState(false);
  const [notifOpen, setNotifOpen] = React.useState(false);
  const [profileOpen, setProfileOpen] = React.useState(false);
  const [theme, setTheme] = React.useState<"light" | "dark">("light");

  React.useEffect(() => {
    if (!isLoading && !token) {
      router.replace("/login/employee");
    }
    if (!isLoading && token && readAccessTokenType(token) === "platform_access") {
      router.replace("/platform");
    }
  }, [isLoading, token, router]);

  React.useEffect(() => {
    const saved = window.localStorage.getItem("karyahr-theme");
    const initial = saved === "dark" ? "dark" : "light";
    setTheme(initial);
    document.documentElement.setAttribute("data-theme", initial);
    if (window.innerWidth >= 768 && window.innerWidth < 1024) {
      setCollapsed(true);
    }
  }, []);

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.setAttribute("data-theme", next);
    window.localStorage.setItem("karyahr-theme", next);
  };

  React.useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "j") {
        e.preventDefault();
        setCopilotOpen((prev) => !prev);
      } else if (
        e.key === "[" &&
        !["INPUT", "TEXTAREA"].includes((e.target as HTMLElement)?.tagName)
      ) {
        setCollapsed((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  const notifQ = useQuery({
    queryKey: ["notifications", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<NotificationFeed>("/notifications?limit=15", { token }),
    refetchInterval: 60000,
  });

  const permSet = React.useMemo(() => new Set(me?.permissions ?? []), [me]);

  const inboxQ = useQuery({
    queryKey: ["inbox-count", me?.tenant_id],
    enabled: Boolean(
      token &&
        [
          "leave.approve",
          "attendance.approve",
          "payroll.run.approve",
          "expense.approve",
          "emp.approve",
          "exit.approve",
          "recruitment.approve",
          "performance.approve",
        ].some((permission) => permSet.has(permission))
    ),
    queryFn: () => apiFetch<{ total: number }>("/inbox", { token }),
    refetchInterval: 60000,
  });

  const attendanceQ = useQuery({
    queryKey: ["shell-attendance", me?.tenant_id, me?.employee_id],
    enabled: Boolean(token && me?.employee_id),
    queryFn: () => apiFetch<TodayAttendance>("/attendance/today", { token }),
    refetchInterval: 60000,
  });

  const breaksQ = useQuery({
    queryKey: ["shell-breaks", me?.tenant_id, me?.employee_id],
    enabled: Boolean(token && me?.employee_id),
    queryFn: () => apiFetch<BreakToday>("/attendance/breaks/today", { token }),
    refetchInterval: 30000,
  });

  const readAllMut = useMutation({
    mutationFn: () => apiFetch("/notifications/read-all", { method: "POST", token }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["notifications"] });
    },
  });

  const unread = notifQ.data?.unread_count ?? 0;
  const inboxCount = inboxQ.data?.total ?? 0;
  const onBreak = Boolean(breaksQ.data?.active_break);
  const punchedIn = attendanceQ.data?.last_punch_type === "in";
  const liveLabel = onBreak
    ? "On break"
    : punchedIn
      ? attendanceQ.data?.shift_name
        ? `On shift · ${attendanceQ.data.shift_name}`
        : "Punched in"
      : null;

  const mobileTabs = React.useMemo(() => {
    const third = permSet.has("attendance.view")
      ? { href: "/breaks", label: "Breaks", icon: Coffee }
      : permSet.has("production.view")
        ? { href: "/production", label: "Production", icon: ChartLineUp }
        : { href: "/ess", label: "Policies", icon: List };
    return [
      { href: "/dashboard", label: "Home", icon: House },
      ...(permSet.has("attendance.view")
        ? [{ href: "/attendance", label: "Attendance", icon: FingerprintSimple }]
        : []),
      third,
      ...(permSet.has("leave.view") ? [{ href: "/leave", label: "Leave", icon: CalendarX }] : []),
    ].slice(0, 4);
  }, [permSet]);

  return (
    <div className="flex min-h-screen bg-[var(--karya-bg-canvas)] text-[var(--karya-text-primary)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-[var(--karya-brand)] focus:px-3 focus:py-2 focus:text-white"
      >
        Skip to main content
      </a>

      <Sidebar
        me={me}
        collapsed={collapsed}
        onToggleCollapse={() => setCollapsed((value) => !value)}
        inboxCount={inboxCount}
      />

      <div className="flex min-w-0 flex-1 flex-col pb-[calc(4rem+env(safe-area-inset-bottom))] md:pb-0">
        <header className="sticky top-0 z-30 flex h-14 min-w-0 items-center gap-2 border-b border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 md:gap-3 md:px-6">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-[var(--karya-text-primary)] md:hidden"
              aria-label={mobileMenuOpen ? "Close menu" : "Open menu"}
              aria-expanded={mobileMenuOpen}
              onClick={() => setMobileMenuOpen((open) => !open)}
            >
              {mobileMenuOpen ? <X size={20} /> : <List size={20} />}
            </button>
            <span className="shrink-0 md:hidden">
              <KaryaLogo href="/dashboard" className="h-8" />
            </span>
            <p className="hidden min-w-0 truncate text-[13px] font-medium text-[var(--karya-text-secondary)] md:block">
              {navLabelForPath(pathname)}
            </p>
          </div>

          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            aria-label="Search pages, employees, actions"
            className="hidden h-9 min-w-[11rem] w-[min(100%,23rem)] max-w-[23rem] shrink items-center gap-2 overflow-hidden rounded-lg border border-[var(--karya-border-default)] bg-[var(--karya-bg-canvas)] px-3 text-left text-[13px] leading-none text-[var(--karya-text-muted)] hover:border-[var(--karya-border-strong)] sm:flex"
          >
            <MagnifyingGlass size={14} aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate whitespace-nowrap">
              Search pages, employees, actions...
            </span>
            <kbd className="hidden shrink-0 whitespace-nowrap rounded border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-1.5 py-0.5 font-mono text-[11px] leading-none lg:inline">
              Ctrl K
            </kbd>
          </button>

          <div className="relative ml-auto flex shrink-0 items-center gap-1 sm:gap-2">
            {liveLabel && (
              <Link
                href={onBreak ? "/breaks" : "/attendance"}
                className="hidden h-8 items-center rounded-full bg-[var(--karya-brand-soft)] px-2.5 text-[12px] font-medium text-[var(--karya-brand)] sm:inline-flex"
              >
                {liveLabel}
              </Link>
            )}

            {me && (me.accounts?.length ?? 0) > 1 && (
              <select
                aria-label="Switch account"
                value={me.active_role ?? me.accounts?.[0]?.role_code ?? ""}
                onChange={(e) => void switchAccount(e.target.value)}
                className="hidden h-9 rounded-lg border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-2 text-[13px] lg:block"
              >
                {me.accounts?.map((account) => (
                  <option key={account.role_code} value={account.role_code}>
                    {account.label}
                  </option>
                ))}
              </select>
            )}

            {me && me.workspaces.length > 1 && (
              <select
                aria-label="Switch workspace"
                value={me.tenant_id}
                onChange={(e) => void switchWorkspace(e.target.value)}
                className="hidden h-9 rounded-lg border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-2 text-[13px] lg:block"
              >
                {me.workspaces.map((ws) => (
                  <option key={ws.tenant_id} value={ws.tenant_id}>
                    {ws.tenant_name}
                  </option>
                ))}
              </select>
            )}

            {permSet.has("ai.copilot.use") && (
              <button
                type="button"
                aria-label="Open AI HR Co-Pilot (Ctrl+J)"
                onClick={() => setCopilotOpen(true)}
                className="hidden h-9 items-center gap-1.5 rounded-lg border border-[var(--karya-border-default)] bg-[var(--karya-bg-subtle)] px-2.5 text-[12.5px] font-medium text-[var(--karya-brand)] hover:border-[var(--karya-brand)] sm:flex"
              >
                <Sparkle size={14} weight="duotone" aria-hidden="true" />
                <span className="hidden xl:inline">AI Co-Pilot</span>
              </button>
            )}

            <button
              type="button"
              aria-label="Notifications"
              onClick={() => {
                setNotifOpen((value) => !value);
                setProfileOpen(false);
              }}
              className="relative flex h-11 w-11 items-center justify-center rounded-lg text-[var(--karya-text-secondary)] hover:bg-[var(--karya-bg-subtle)] md:h-9 md:w-9"
            >
              <Bell size={18} />
              {unread > 0 && (
                <span className="absolute right-1 top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[var(--karya-danger-fg)] px-1 text-[10px] font-semibold text-white">
                  {unread > 9 ? "9+" : unread}
                </span>
              )}
            </button>

            {notifOpen && (
              <div className="absolute right-0 top-12 z-50 w-80 rounded-xl border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] shadow-lg">
                <div className="flex items-center justify-between border-b border-[var(--karya-border-default)] px-3.5 py-2.5">
                  <span className="text-[13px] font-semibold">Notifications</span>
                  {unread > 0 && (
                    <button
                      type="button"
                      onClick={() => readAllMut.mutate()}
                      className="text-[12px] text-[var(--karya-brand)] hover:underline"
                    >
                      Mark all read
                    </button>
                  )}
                </div>
                <div className="max-h-72 divide-y divide-[var(--karya-border-default)] overflow-y-auto">
                  {(notifQ.data?.items ?? []).length === 0 ? (
                    <div className="p-4 text-center text-[12px] text-[var(--karya-text-muted)]">
                      You are all caught up.
                    </div>
                  ) : (
                    (notifQ.data?.items ?? []).map((item) => (
                      <div
                        key={item.id}
                        className={`px-3.5 py-2.5 text-[12px] ${
                          item.read_at ? "opacity-70" : "bg-[var(--karya-brand-soft)]/30"
                        }`}
                      >
                        <div className="font-medium text-[var(--karya-text-primary)]">{item.title}</div>
                        <div className="mt-0.5 text-[var(--karya-text-secondary)]">{item.body}</div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {me && (
              <div className="relative">
                <button
                  type="button"
                  aria-label="Open profile menu"
                  aria-expanded={profileOpen}
                  onClick={() => {
                    setProfileOpen((value) => !value);
                    setNotifOpen(false);
                  }}
                  className="inline-flex h-11 items-center gap-2 rounded-lg px-1.5 hover:bg-[var(--karya-bg-subtle)] md:h-9"
                >
                  <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--karya-brand-soft)] text-[11px] font-semibold text-[var(--karya-brand)]">
                    {me.full_name
                      .split(/\s+/)
                      .slice(0, 2)
                      .map((part) => part[0]?.toUpperCase() ?? "")
                      .join("")}
                  </span>
                  <span className="hidden max-w-[9rem] truncate text-[13px] font-medium xl:inline">
                    {me.full_name}
                  </span>
                </button>
                {profileOpen && (
                  <div className="absolute right-0 top-12 z-50 w-56 rounded-xl border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] p-2 shadow-lg">
                    <p className="px-2 py-1 text-[13px] font-medium">{me.full_name}</p>
                    <p className="px-2 pb-2 text-[12px] text-[var(--karya-text-muted)]">
                      {formatRoleList(me.role_codes)}
                    </p>
                    {(me.accounts?.length ?? 0) > 1 &&
                      me.accounts?.map((account) => (
                        <button
                          key={account.role_code}
                          type="button"
                          onClick={() => void switchAccount(account.role_code)}
                          className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-[13px] hover:bg-[var(--karya-bg-subtle)]"
                        >
                          {account.role_code === me.active_role ? "Using " : "Switch to "}
                          {account.label}
                        </button>
                      ))}
                    <Link
                      href="/change-password"
                      onClick={() => setProfileOpen(false)}
                      className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-[13px] hover:bg-[var(--karya-bg-subtle)]"
                    >
                      Change password
                    </Link>
                    <button
                      type="button"
                      onClick={toggleTheme}
                      className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-[13px] hover:bg-[var(--karya-bg-subtle)]"
                    >
                      {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
                      {theme === "dark" ? "Light theme" : "Dark theme"}
                    </button>
                    <button
                      type="button"
                      onClick={() => void logout()}
                      className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-[13px] text-[var(--karya-danger-fg)] hover:bg-[var(--karya-bg-subtle)]"
                    >
                      <SignOut size={16} />
                      Sign out
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </header>

        <MobileMenu
          me={me}
          open={mobileMenuOpen}
          onClose={() => setMobileMenuOpen(false)}
          onLogout={() => void logout()}
        />

        <main id="main-content" className="mx-auto w-full min-w-0 max-w-[1440px] flex-1 p-4 md:p-6">
          {children}
        </main>
      </div>

      <nav
        aria-label="Mobile navigation"
        className="fixed bottom-0 left-0 right-0 z-40 flex items-center justify-around border-t border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] pb-[env(safe-area-inset-bottom)] md:hidden"
      >
        {mobileTabs.map((item) => {
          const Icon = item.icon;
          const active = pathname === item.href;
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`flex min-h-[44px] min-w-[44px] flex-col items-center justify-center gap-0.5 px-2 py-1.5 text-[11px] font-medium ${
                active ? "text-[var(--karya-brand)]" : "text-[var(--karya-text-secondary)]"
              }`}
            >
              <Icon size={18} weight="duotone" aria-hidden="true" />
              <span>{item.label}</span>
            </Link>
          );
        })}
        <button
          type="button"
          onClick={() => setMobileMenuOpen(true)}
          className="flex min-h-[44px] min-w-[44px] flex-col items-center justify-center gap-0.5 px-2 py-1.5 text-[11px] font-medium text-[var(--karya-text-secondary)]"
        >
          <DotsThree size={18} weight="bold" aria-hidden="true" />
          <span>More</span>
        </button>
      </nav>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} me={me} />
      {permSet.has("ai.copilot.use") && (
        <CopilotDrawer open={copilotOpen} onClose={() => setCopilotOpen(false)} />
      )}
    </div>
  );
}
