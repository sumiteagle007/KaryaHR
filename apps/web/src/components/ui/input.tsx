"use client";

import * as React from "react";
import { AlertCircle } from "lucide-react";
import { cn } from "@/lib/utils";

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label: string;
  error?: string;
  helperText?: string;
}

export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  (
    { id, label, error, helperText, required, className, readOnly, ...props },
    ref,
  ) => {
    const generatedId = React.useId();
    const inputId = id ?? generatedId;
    const errorId = `${inputId}-error`;
    const helperId = `${inputId}-helper`;

    return (
      <div className="flex flex-col gap-2">
        <label
          htmlFor={inputId}
          className="karya-caption text-[var(--karya-text-primary)]"
        >
          {label}
          {required && (
            <span
              className="ml-1 text-[var(--karya-danger-fg)]"
              aria-hidden="true"
            >
              *
            </span>
          )}
        </label>
        <input
          ref={ref}
          id={inputId}
          required={required}
          aria-required={required || undefined}
          aria-invalid={error ? "true" : undefined}
          aria-describedby={error ? errorId : helperText ? helperId : undefined}
          className={cn(
            "h-12 w-full rounded-[var(--karya-radius-sm)] border bg-[var(--karya-glass-1-fill)] px-4 text-[16px] leading-6 text-[var(--karya-text-primary)] placeholder:text-[var(--karya-text-muted)] transition-[border-color,background-color] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] md:h-10",
            error
              ? "border-[var(--karya-danger-fg)]"
              : "border-[var(--karya-border-default)] hover:border-[var(--karya-border-strong)] hover:bg-[var(--karya-glass-1-fill-hover)]",
            "disabled:cursor-not-allowed disabled:bg-[var(--karya-bg-subtle)] disabled:opacity-60",
            readOnly &&
              "bg-[var(--karya-bg-subtle)] text-[var(--karya-text-secondary)]",
            className,
          )}
          readOnly={readOnly}
          {...props}
        />
        {error ? (
          <p
            id={errorId}
            role="alert"
            className="karya-caption flex items-center gap-2 text-[var(--karya-danger-fg)]"
          >
            <AlertCircle
              className="h-4 w-4 shrink-0"
              strokeWidth={1.5}
              aria-hidden="true"
            />
            <span>{error}</span>
          </p>
        ) : helperText ? (
          <p
            id={helperId}
            className="karya-caption text-[var(--karya-text-muted)]"
          >
            {helperText}
          </p>
        ) : null}
      </div>
    );
  },
);
Input.displayName = "Input";
