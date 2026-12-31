"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-client";
import { readAccessTokenType, useAuth } from "@/lib/auth-context";
import { KaryaLogo } from "@/components/brand/logo";
import { Button } from "@/components/ui/button";

interface PlatformSession {
  identity_id: string;
  email: string;
  full_name: string;
  mfa_enabled: boolean;
}

const NAV = [
  { href: "/platform", label: "Overview" },
  { href: "/platform/workspaces", label: "Workspaces" },
  { href: "/platform/activity", label: "Activity" },
  { href: "/platform/change-password", label: "Change password" },
];

export default function PlatformLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { token, isLoading, logout } = useAuth();
  const sessionFailureHandled = React.useRef(false);

  React.useEffect(() => {
    document.title = "KaryaHR Platform Console";
  }, []);

  React.useEffect(() => {
    if (isLoading) return;
    if (!token) {
      if (!sessionFailureHandled.current) {
        router.replace("/login/platform");
      }
      return;
    }
    if (readAccessTokenType(token) !== "platform_access") {
      router.replace("/dashboard");
    }
  }, [isLoading, token, router]);

  const sessionQ = useQuery({
    queryKey: ["platform", "session", token],
    enabled: Boolean(token) && readAccessTokenType(token) === "platform_access",
    queryFn: () =>
      apiFetch<PlatformSession>("/platform/console/session", { token }),
    retry: false,
  });

  React.useEffect(() => {
    if (!sessionQ.isError || sessionFailureHandled.current) return;
    sessionFailureHandled.current = true;
    void logout().finally(() => {
      router.replace("/login/platform?error=console");
    });
  }, [sessionQ.isError, logout, router]);

  if (
    isLoading ||
    !token ||
    readAccessTokenType(token) !== "platform_access" ||
    sessionQ.isLoading
  ) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--karya-bg-canvas)] text-[var(--karya-text-secondary)]">
        Opening KaryaHR Platform Console…
      </div>
    );
  }

  if (!sessionQ.data) {
    return null;
  }

  return (
    <div className="min-h-screen bg-[var(--karya-bg-canvas)] text-[var(--karya-text-primary)]">
      <header className="karya-glass-1 border-x-0 border-t-0">
        <div className="mx-auto flex max-w-[1440px] items-center gap-4 px-4 py-3 md:px-6">
          <KaryaLogo href="/platform" className="h-8" />
          <div className="min-w-0">
            <p className="text-[16px] leading-6 font-semibold">
              Platform Console
            </p>
            <p className="karya-caption truncate text-[var(--karya-text-muted)]">
              {sessionQ.data.full_name} · {sessionQ.data.email}
            </p>
          </div>
          <nav
            className="ml-auto hidden items-center gap-2 md:flex"
            aria-label="Platform Console"
          >
            {NAV.map((item) => {
              const active =
                pathname === item.href ||
                (item.href !== "/platform" && pathname.startsWith(item.href));
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`inline-flex min-h-10 items-center rounded-[var(--karya-radius-sm)] px-3 text-[16px] leading-6 font-medium ${
                    active
                      ? "bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]"
                      : "text-[var(--karya-text-secondary)] hover:bg-[var(--karya-bg-subtle)]"
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
          <Button variant="outline" size="sm" onClick={() => void logout()}>
            Sign out
          </Button>
        </div>
        <nav
          className="flex gap-2 overflow-x-auto px-4 pb-3 md:hidden"
          aria-label="Platform Console mobile"
        >
          {NAV.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="inline-flex min-h-12 items-center rounded-[var(--karya-radius-sm)] px-3 text-[16px] leading-6 font-medium text-[var(--karya-text-secondary)]"
            >
              {item.label}
            </Link>
          ))}
        </nav>
      </header>
      <main className="mx-auto w-full max-w-[1440px] p-4 md:p-6">
        {children}
      </main>
    </div>
  );
}
