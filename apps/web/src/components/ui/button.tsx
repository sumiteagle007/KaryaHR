"use client";

import * as React from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "outline" | "ghost" | "destructive";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
}

const variantClasses: Record<NonNullable<ButtonProps["variant"]>, string> = {
  primary:
    "border border-transparent bg-[var(--karya-brand-solid)] text-white opacity-100 hover:bg-[var(--karya-brand-hover)]",
  secondary: "karya-glass-1 text-[var(--karya-text-primary)] opacity-100",
  outline: "karya-glass-1 text-[var(--karya-text-primary)] opacity-100",
  ghost:
    "border border-transparent bg-transparent text-[var(--karya-text-secondary)] hover:bg-[var(--karya-glass-1-fill-hover)] hover:text-[var(--karya-text-primary)]",
  destructive:
    "border border-transparent bg-[var(--karya-danger-fg)] text-[#090b10] hover:opacity-95",
};

const sizeClasses: Record<NonNullable<ButtonProps["size"]>, string> = {
  sm: "min-h-12 px-4 text-[16px] leading-6 md:min-h-10",
  md: "min-h-12 px-4 text-[16px] leading-6 md:min-h-10",
  lg: "min-h-12 px-6 text-[16px] leading-6",
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      className,
      variant = "primary",
      size = "md",
      loading = false,
      disabled,
      children,
      type = "button",
      ...props
    },
    ref,
  ) => {
    const isDisabled = Boolean(disabled || loading);
    return (
      <button
        ref={ref}
        type={type}
        disabled={isDisabled}
        aria-busy={loading || undefined}
        className={cn(
          "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-[var(--karya-radius-sm)] font-medium transition-[background-color,border-color,color,opacity] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] active:scale-[0.99] disabled:cursor-not-allowed disabled:opacity-50",
          variantClasses[variant],
          sizeClasses[size],
          className,
        )}
        {...props}
      >
        {loading && (
          <Loader2
            className="h-4 w-4 shrink-0 animate-spin"
            strokeWidth={1.5}
            aria-hidden="true"
          />
        )}
        {children}
      </button>
    );
  },
);
Button.displayName = "Button";
