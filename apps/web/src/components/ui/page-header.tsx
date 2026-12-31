import * as React from "react";
import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  status,
  actions,
  className,
}: {
  title: string;
  description?: string;
  status?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between",
        className,
      )}
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="karya-page-title text-[var(--karya-text-primary)]">
            {title}
          </h1>
          {status}
        </div>
        {description && (
          <p className="mt-2 max-w-3xl text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            {description}
          </p>
        )}
      </div>
      {actions && (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {actions}
        </div>
      )}
    </div>
  );
}

export function PageShell({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("space-y-6 md:space-y-8", className)}>{children}</div>
  );
}
