"use client";

import * as React from "react";
import Link from "next/link";
import { cn } from "@/lib/utils";
import { IconBadge, type IconDomain } from "@/components/ui/icon-badge";

export function KpiCard({
  label,
  value,
  hint,
  href,
  icon,
  domain = "core",
  sparkline,
  className,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  href?: string;
  icon: React.ReactNode;
  domain?: IconDomain;
  sparkline?: React.ReactNode;
  className?: string;
}) {
  const body = (
    <>
      <div className="flex items-start justify-between gap-3">
        <p className="karya-caption text-[var(--karya-text-secondary)]">
          {label}
        </p>
        <IconBadge domain={domain} size="kpi">
          {icon}
        </IconBadge>
      </div>
      <p className="karya-kpi-value mt-3 text-[var(--karya-text-primary)]">
        {value}
      </p>
      {hint && (
        <p className="karya-caption mt-2 text-[var(--karya-text-muted)]">
          {hint}
        </p>
      )}
      {sparkline && <div className="mt-3 h-10">{sparkline}</div>}
      {href && (
        <p className="karya-caption mt-3 text-[var(--karya-brand)]">Open →</p>
      )}
    </>
  );

  const classes = cn(
    "karya-glass-1 rounded-[var(--karya-radius-md)] p-4 md:p-6",
    href &&
      "transition-[border-color,background-color] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:border-[var(--karya-brand)]",
    className,
  );

  if (href) {
    return (
      <Link href={href} className={classes}>
        {body}
      </Link>
    );
  }
  return <section className={classes}>{body}</section>;
}
