import * as React from "react";
import { cn } from "@/lib/utils";

export function Card({
  className,
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <section
      className={cn(
        "karya-glass-1 rounded-[var(--karya-radius-md)] p-4 md:p-6",
        className,
      )}
    >
      {children}
    </section>
  );
}
