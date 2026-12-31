"use client";

import * as React from "react";
import { ShieldAlert } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";

interface ChangePasswordResponse {
  status: string;
  access_token?: string | null;
}

export function ChangePasswordForm() {
  const { token, setToken } = useAuth();
  const { pushToast } = useToast();
  const [currentPassword, setCurrentPassword] = React.useState("");
  const [newPassword, setNewPassword] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [serverError, setServerError] = React.useState<string | null>(null);
  const [success, setSuccess] = React.useState<string | null>(null);

  const onSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setServerError(null);
    setSuccess(null);
    if (!token) {
      setServerError("Sign in again to change your password.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiFetch<ChangePasswordResponse>(
        "/auth/change-password",
        {
          method: "POST",
          token,
          body: JSON.stringify({
            current_password: currentPassword,
            new_password: newPassword,
          }),
        },
      );
      if (res.access_token) {
        setToken(res.access_token);
      }
      setCurrentPassword("");
      setNewPassword("");
      const message = "Password updated. You are still signed in.";
      setSuccess(message);
      pushToast({
        tone: "success",
        title: "Password updated",
        description: message,
      });
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Unable to change password.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="max-w-lg">
      {serverError && (
        <div
          role="alert"
          className="mb-4 flex items-start gap-2 rounded-[var(--karya-radius-sm)] border border-[var(--karya-danger-border)] bg-[var(--karya-danger-bg)] p-3 text-[16px] leading-6 text-[var(--karya-danger-fg)]"
        >
          <ShieldAlert className="mt-1 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{serverError}</span>
        </div>
      )}
      {success && (
        <p
          role="status"
          className="mb-4 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-subtle)] p-3 text-[16px] leading-6 text-[var(--karya-text-primary)]"
        >
          {success}
        </p>
      )}
      <form onSubmit={onSubmit} className="space-y-4">
        <Input
          label="Current Password"
          type="password"
          required
          autoComplete="current-password"
          value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)}
        />
        <Input
          label="New Password"
          type="password"
          required
          minLength={12}
          autoComplete="new-password"
          helperText="Minimum 12 characters, with letters and numbers."
          value={newPassword}
          onChange={(e) => setNewPassword(e.target.value)}
        />
        <Button type="submit" loading={busy}>
          Update Password
        </Button>
      </form>
    </Card>
  );
}
