"use client";

import * as React from "react";
import Link from "next/link";
import { SignOut } from "@phosphor-icons/react";
import type { AuthMe } from "@/lib/auth-context";
import { KaryaLogo } from "@/components/brand/logo";
import { IconBadge } from "@/components/ui/icon-badge";
import { filterNavForUser } from "@/config/navigation";
import { formatLabel } from "@/lib/format-label";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (
    parts
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase() ?? "")
      .join("") || "KH"
  );
}

export function MobileMenu({
  me,
  open,
  onClose,
  onLogout,
}: {
  me: AuthMe | null;
  open: boolean;
  onClose: () => void;
  onLogout: () => void;
}) {
  React.useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const items = filterNavForUser(me);
  const role =
    me?.role_codes.find((code) => code !== "employee") ?? me?.role_codes[0];

  return (
    <div className="fixed inset-0 z-50 md:hidden">
      <button
        type="button"
        aria-label="Close menu"
        className="absolute inset-0 bg-[var(--karya-scrim)]"
        onClick={onClose}
      />
      <aside className="karya-glass-2 absolute inset-y-0 left-0 flex w-[min(86vw,320px)] flex-col pb-[calc(4.5rem+env(safe-area-inset-bottom))]">
        <div className="border-b border-[var(--karya-border-default)] px-4 pb-4 pt-6">
          <KaryaLogo href="/dashboard" className="h-8" />
          <div className="mt-4 flex items-center gap-3">
            <span className="flex h-12 w-12 items-center justify-center rounded-full bg-[var(--karya-brand-soft)] text-[16px] leading-6 font-semibold text-[var(--karya-brand)]">
              {initials(me?.full_name ?? "")}
            </span>
            <div className="min-w-0">
              <p className="truncate text-[16px] leading-6 font-semibold">
                {me?.full_name}
              </p>
              {role && (
                <span className="karya-caption mt-1 inline-flex rounded-full bg-[var(--karya-bg-subtle)] px-2 py-1 text-[var(--karya-text-secondary)]">
                  {formatLabel(role)}
                </span>
              )}
            </div>
          </div>
        </div>
        <nav aria-label="Menu" className="flex-1 overflow-y-auto py-2">
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <Link
                key={item.id}
                href={item.href}
                onClick={onClose}
                className="flex min-h-12 items-center gap-3 px-4 text-[16px] leading-6 text-[var(--karya-text-primary)]"
              >
                <IconBadge domain={item.domain} size="nav">
                  <Icon size={16} weight="regular" aria-hidden="true" />
                </IconBadge>
                {item.label}
              </Link>
            );
          })}
        </nav>
        <Link
          href="/change-password"
          onClick={onClose}
          className="flex min-h-12 items-center gap-3 border-t border-[var(--karya-border-default)] px-4 text-[16px] leading-6 font-medium text-[var(--karya-text-primary)]"
        >
          Change password
        </Link>
        <button
          type="button"
          onClick={onLogout}
          className="flex min-h-12 items-center gap-3 px-4 text-[16px] leading-6 font-medium text-[var(--karya-danger-fg)]"
        >
          <SignOut size={20} aria-hidden="true" />
          Sign out
        </button>
      </aside>
    </div>
  );
}
