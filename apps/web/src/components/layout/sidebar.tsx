"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { CaretLeft, CaretRight } from "@phosphor-icons/react";
import { cn } from "@/lib/utils";
import type { AuthMe } from "@/lib/auth-context";
import { KaryaLogo } from "@/components/brand/logo";
import { IconBadge } from "@/components/ui/icon-badge";
import { filterNavForUser, NAV_ITEMS, type NavItem } from "@/config/navigation";

export { filterNavForUser, NAV_ITEMS, type NavItem };

export function Sidebar({
  me,
  collapsed,
  onToggleCollapse,
  inboxCount = 0,
}: {
  me: AuthMe | null;
  collapsed: boolean;
  onToggleCollapse: () => void;
  inboxCount?: number;
}) {
  const pathname = usePathname();
  const visibleItems = React.useMemo(() => filterNavForUser(me), [me]);
  const groups = React.useMemo(() => {
    const order: string[] = [];
    const map = new Map<string, NavItem[]>();
    for (const item of visibleItems) {
      if (!map.has(item.group)) {
        map.set(item.group, []);
        order.push(item.group);
      }
      map.get(item.group)?.push(item);
    }
    return order.map((group) => ({ group, items: map.get(group) ?? [] }));
  }, [visibleItems]);

  return (
    <aside
      aria-label="Primary navigation"
      className={cn(
        "karya-glass-1 hidden flex-col border-y-0 border-l-0 transition-[width] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] md:flex",
        collapsed ? "w-16" : "w-72",
      )}
    >
      <div className="flex h-16 items-center justify-between border-b border-[var(--karya-border-default)] px-3">
        {!collapsed ? (
          <div className="flex min-w-0 items-center gap-2 overflow-hidden">
            <KaryaLogo href="/dashboard" className="h-8" />
          </div>
        ) : (
          <KaryaLogo
            href="/dashboard"
            className="h-8 w-8 object-cover object-left"
          />
        )}
        <button
          type="button"
          onClick={onToggleCollapse}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="inline-flex h-10 w-10 items-center justify-center rounded-[var(--karya-radius-sm)] text-[var(--karya-text-muted)] hover:bg-[var(--karya-glass-1-fill-hover)] hover:text-[var(--karya-text-primary)]"
        >
          {collapsed ? <CaretRight size={16} /> : <CaretLeft size={16} />}
        </button>
      </div>

      <nav className="flex-1 space-y-6 overflow-y-auto px-2 py-4">
        {groups.map(({ group, items }) => (
          <div key={group}>
            {!collapsed && (
              <p className="karya-caption mb-2 px-2 uppercase text-[var(--karya-text-muted)]">
                {group}
              </p>
            )}
            <div className="space-y-1">
              {items.map((item) => {
                const Icon = item.icon;
                const hrefPath = item.href.split("#")[0];
                const active = pathname === hrefPath;
                return (
                  <Link
                    key={item.id}
                    href={item.href}
                    title={item.label}
                    aria-label={item.label}
                    className={cn(
                      "relative flex min-h-10 items-center gap-3 rounded-[var(--karya-radius-sm)] px-2 text-[16px] leading-6 transition-colors duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)]",
                      collapsed && "justify-center px-0",
                      active
                        ? "bg-[var(--karya-brand-soft)] font-semibold text-[var(--karya-brand)]"
                        : "font-medium text-[var(--karya-text-secondary)] hover:bg-[var(--karya-glass-1-fill-hover)] hover:text-[var(--karya-text-primary)]",
                    )}
                  >
                    {active && (
                      <span
                        className="absolute bottom-2 left-0 top-2 w-1 rounded-full bg-[var(--karya-brand)]"
                        aria-hidden="true"
                      />
                    )}
                    <IconBadge domain={item.domain} size="nav" active={active}>
                      <Icon size={16} weight="regular" aria-hidden="true" />
                    </IconBadge>
                    {!collapsed && (
                      <span className="flex min-w-0 flex-1 items-center justify-between gap-2">
                        <span className="truncate">{item.label}</span>
                        {item.id === "inbox" && inboxCount > 0 && (
                          <span className="karya-caption rounded-full bg-[var(--karya-brand-solid)] px-2 py-1 text-white tabular-nums">
                            {inboxCount > 99 ? "99+" : inboxCount}
                          </span>
                        )}
                      </span>
                    )}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>
    </aside>
  );
}
