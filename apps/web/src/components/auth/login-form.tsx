"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ShieldAlert } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import {
  readAccessTokenType,
  useAuth,
  type WorkspaceSummary,
} from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { KaryaLogo } from "@/components/brand/logo";

export type LoginMode = "employee" | "platform";

const credentialsSchema = z.object({
  email: z.string().email("Enter a valid work email address."),
  password: z.string().min(8, "Password must be at least 8 characters."),
  tenant_slug: z.string().optional(),
});

type LoginFormValues = z.infer<typeof credentialsSchema>;

interface AccountChoice {
  role_code: string;
  label: string;
}

interface LoginResponse {
  status:
    | "authenticated"
    | "mfa_required"
    | "mfa_enrollment_required"
    | "password_change_required"
    | "select_workspace"
    | "select_role";
  access_token?: string;
  mfa_challenge_token?: string;
  workspaces: WorkspaceSummary[];
  accounts?: AccountChoice[];
  session_scope?: "workspace" | "platform";
  is_platform_admin?: boolean;
}

function isPlatformResult(res: LoginResponse): boolean {
  return res.session_scope === "platform" || res.is_platform_admin === true;
}

export function LoginForm({
  mode,
  initialError = null,
}: {
  mode: LoginMode;
  initialError?: string | null;
}) {
  const router = useRouter();
  const { token, isLoading, setToken } = useAuth();
  const { pushToast } = useToast();
  const requireWorkspace = mode === "employee";

  React.useEffect(() => {
    if (!isLoading && token) {
      router.replace(
        readAccessTokenType(token) === "platform_access"
          ? "/platform"
          : "/dashboard",
      );
    }
  }, [isLoading, token, router]);

  const [step, setStep] = React.useState<
    | "credentials"
    | "workspace"
    | "account"
    | "mfa"
    | "enroll_mfa"
    | "forgot_password"
    | "reset_password"
    | "change_password"
  >("credentials");
  const [challengeToken, setChallengeToken] = React.useState<string | null>(
    null,
  );
  const [workspaces, setWorkspaces] = React.useState<WorkspaceSummary[]>([]);
  const [accounts, setAccounts] = React.useState<AccountChoice[]>([]);
  const [selectedSlug, setSelectedSlug] = React.useState<string | null>(null);
  const [mfaCode, setMfaCode] = React.useState("");
  const [mfaSecret, setMfaSecret] = React.useState<string | null>(null);
  const [mfaUri, setMfaUri] = React.useState<string | null>(null);
  const [mfaBusy, setMfaBusy] = React.useState(false);
  const [serverError, setServerError] = React.useState<string | null>(
    initialError,
  );

  const [resetEmail, setResetEmail] = React.useState("");
  const [resetCode, setResetCode] = React.useState("");
  const [newPassword, setNewPassword] = React.useState("");
  const [resetNotice, setResetNotice] = React.useState<string | null>(null);
  const [resetBusy, setResetBusy] = React.useState(false);
  const [pendingEmail, setPendingEmail] = React.useState("");
  const [pendingPassword, setPendingPassword] = React.useState("");
  const [changedPassword, setChangedPassword] = React.useState("");

  const schema = React.useMemo(
    () =>
      credentialsSchema.superRefine((values, ctx) => {
        if (requireWorkspace && !values.tenant_slug?.trim()) {
          ctx.addIssue({
            code: z.ZodIssueCode.custom,
            path: ["tenant_slug"],
            message: "Enter your workspace slug.",
          });
        }
      }),
    [requireWorkspace],
  );

  const {
    register,
    handleSubmit,
    getValues,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(schema),
  });

  const workspaceForRequest = (explicit?: string) => {
    if (mode === "platform") return undefined;
    return (
      explicit?.trim() ||
      selectedSlug ||
      getValues("tenant_slug")?.trim() ||
      undefined
    );
  };

  const rejectWrongLoginPath = (res: LoginResponse): boolean => {
    if (mode === "employee" && isPlatformResult(res)) {
      setServerError("Platform Owner accounts must use Platform owner login.");
      return true;
    }
    if (
      mode === "platform" &&
      res.status !== "password_change_required" &&
      !isPlatformResult(res)
    ) {
      setServerError(
        "This sign-in is for the Platform Owner. Use Employee login for a workspace.",
      );
      return true;
    }
    return false;
  };

  const handleAuthResult = async (res: LoginResponse) => {
    if (rejectWrongLoginPath(res)) {
      return;
    }
    if (res.status === "authenticated" && res.access_token) {
      setToken(res.access_token);
      router.replace(
        res.session_scope === "platform" ? "/platform" : "/dashboard",
      );
      return;
    }
    setChallengeToken(res.mfa_challenge_token ?? null);
    setWorkspaces(res.workspaces);
    setAccounts(res.accounts ?? []);
    if (res.workspaces[0]?.tenant_slug) {
      setSelectedSlug(res.workspaces[0].tenant_slug);
    }

    if (res.status === "select_workspace") {
      setStep("workspace");
      return;
    }
    if (res.status === "select_role") {
      setStep("account");
      return;
    }
    if (res.status === "mfa_required") {
      setStep("mfa");
      return;
    }
    if (res.status === "password_change_required") {
      setStep("change_password");
      return;
    }
    if (res.status === "mfa_enrollment_required" && res.mfa_challenge_token) {
      const setup = await apiFetch<{ secret: string; otpauth_uri: string }>(
        `/auth/mfa/setup?mfa_challenge_token=${encodeURIComponent(res.mfa_challenge_token)}`,
        { method: "POST" },
      );
      setMfaSecret(setup.secret);
      setMfaUri(setup.otpauth_uri);
      setStep("enroll_mfa");
    }
  };

  const onSubmitCredentials = async (values: LoginFormValues) => {
    setServerError(null);
    try {
      const res = await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: values.email,
          password: values.password,
          tenant_slug: workspaceForRequest(values.tenant_slug),
        }),
      });
      setPendingEmail(values.email);
      setPendingPassword(values.password);
      await handleAuthResult(res);
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.message : "Unable to sign in right now.";
      setServerError(msg);
    }
  };

  const onSelectWorkspace = async (slug: string) => {
    setServerError(null);
    setSelectedSlug(slug);
    const values = getValues();
    try {
      const res = await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: values.email,
          password: values.password,
          tenant_slug: slug,
        }),
      });
      await handleAuthResult(res);
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Unable to open workspace.",
      );
    }
  };

  const onSelectAccount = async (roleCode: string) => {
    setServerError(null);
    const values = getValues();
    try {
      const res = await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: values.email,
          password: values.password,
          tenant_slug: workspaceForRequest(values.tenant_slug),
          role_code: roleCode,
        }),
      });
      await handleAuthResult(res);
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Unable to open that account.",
      );
    }
  };

  const restartSignIn = () => {
    setStep("credentials");
    setChallengeToken(null);
    setAccounts([]);
    setSelectedSlug(null);
    setMfaCode("");
    setMfaSecret(null);
    setMfaUri(null);
    setServerError(null);
  };

  const onVerifyMfa = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!challengeToken) return;
    setServerError(null);
    setMfaBusy(true);
    try {
      if (step === "enroll_mfa") {
        await apiFetch(
          `/auth/mfa/confirm?mfa_challenge_token=${encodeURIComponent(challengeToken)}`,
          {
            method: "POST",
            body: JSON.stringify({ code: mfaCode }),
          },
        );
        pushToast({ tone: "success", title: "Authenticator MFA enabled" });
      }
      const res = await apiFetch<LoginResponse>("/auth/mfa/verify", {
        method: "POST",
        body: JSON.stringify({
          mfa_challenge_token: challengeToken,
          code: mfaCode,
        }),
      });
      await handleAuthResult(res);
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Invalid authentication code.",
      );
    } finally {
      setMfaBusy(false);
    }
  };

  const onRequestPasswordReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setServerError(null);
    setResetBusy(true);
    try {
      const res = await apiFetch<{
        status: string;
        message: string;
      }>("/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({ email: resetEmail.trim() }),
      });
      setResetNotice(res.message);
      setResetCode("");
      setStep("reset_password");
    } catch (err) {
      setServerError(
        err instanceof ApiError
          ? err.message
          : "Unable to request password reset.",
      );
    } finally {
      setResetBusy(false);
    }
  };

  const onChangeTemporaryPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setServerError(null);
    setResetBusy(true);
    try {
      await apiFetch("/auth/change-temporary-password", {
        method: "POST",
        body: JSON.stringify({
          email: pendingEmail.trim(),
          current_password: pendingPassword,
          new_password: changedPassword,
        }),
      });
      const res = await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: pendingEmail.trim(),
          password: changedPassword,
          tenant_slug: workspaceForRequest(),
        }),
      });
      setPendingPassword(changedPassword);
      setChangedPassword("");
      pushToast({
        tone: "success",
        title: "Password updated",
        description: "Continue signing in with your new password.",
      });
      await handleAuthResult(res);
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Unable to update password.",
      );
    } finally {
      setResetBusy(false);
    }
  };

  const onConfirmPasswordReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setServerError(null);
    setResetBusy(true);
    try {
      await apiFetch("/auth/reset-password", {
        method: "POST",
        body: JSON.stringify({
          email: resetEmail.trim(),
          reset_token: resetCode.trim(),
          new_password: newPassword,
        }),
      });
      pushToast({
        tone: "success",
        title: "Password reset complete",
        description: "Sign in using your updated password.",
      });
      setResetCode("");
      setNewPassword("");
      setResetNotice(null);
      setStep("credentials");
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Unable to reset password.",
      );
    } finally {
      setResetBusy(false);
    }
  };

  const title = mode === "platform" ? "Platform owner login" : "Employee login";
  const subtitle =
    mode === "platform"
      ? "Sign in to open the KaryaHR Platform Console."
      : "Enter your workspace slug so KaryaHR can open the correct workspace.";

  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--karya-bg-canvas)] px-4 py-12">
      <div className="w-full max-w-md space-y-6">
        <div className="text-center">
          <div className="flex justify-center">
            <KaryaLogo href="/" priority className="h-12" />
          </div>
          <h1 className="karya-page-title mt-4 text-[var(--karya-text-primary)]">
            {title}
          </h1>
          <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            {subtitle}
          </p>
        </div>

        <Card>
          {serverError && (
            <div
              role="alert"
              className="mb-4 flex items-start gap-2 rounded-[var(--karya-radius-sm)] border border-[var(--karya-danger-border)] bg-[var(--karya-danger-bg)] p-3 text-[16px] leading-6 text-[var(--karya-danger-fg)]"
            >
              <ShieldAlert
                className="mt-1 h-4 w-4 shrink-0"
                aria-hidden="true"
              />
              <span>{serverError}</span>
            </div>
          )}

          {step === "credentials" && (
            <form
              onSubmit={handleSubmit(onSubmitCredentials)}
              className="space-y-4"
              noValidate
            >
              <Input
                label="Work Email"
                type="email"
                required
                autoComplete="email"
                placeholder="founder@acmeservices.in"
                error={errors.email?.message}
                {...register("email")}
              />
              <Input
                label="Password"
                type="password"
                required
                autoComplete="current-password"
                error={errors.password?.message}
                {...register("password")}
              />
              {requireWorkspace && (
                <Input
                  label="Workspace slug"
                  required
                  placeholder="acme-india"
                  helperText="Required. The workspace slug routes you to the correct workspace."
                  error={errors.tenant_slug?.message}
                  {...register("tenant_slug")}
                />
              )}
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => {
                    setServerError(null);
                    setResetEmail(getValues("email") ?? "");
                    setStep("forgot_password");
                  }}
                  className="karya-caption font-medium text-[var(--karya-brand)] hover:underline"
                >
                  Forgot password?
                </button>
              </div>
              <Button
                type="submit"
                size="lg"
                className="w-full"
                loading={isSubmitting}
              >
                Continue
              </Button>
            </form>
          )}

          {step === "account" && (
            <div className="space-y-3">
              <h2 className="text-[16px] font-semibold">Choose an account</h2>
              <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                This email is linked to more than one account. Select the one
                you want to use.
              </p>
              {accounts.map((account) => (
                <button
                  key={account.role_code}
                  type="button"
                  onClick={() => void onSelectAccount(account.role_code)}
                  className="flex w-full items-center justify-between rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3 text-left hover:bg-[var(--karya-bg-subtle)]"
                >
                  <div>
                    <p className="text-[16px] leading-6 font-medium">
                      {account.label}
                    </p>
                    <p className="karya-caption text-[var(--karya-text-muted)]">
                      {workspaces[0]?.tenant_name ?? "Workspace"}
                    </p>
                  </div>
                  <span className="karya-caption font-medium text-[var(--karya-brand)]">
                    Open
                  </span>
                </button>
              ))}
            </div>
          )}

          {step === "workspace" && (
            <div className="space-y-3">
              <h2 className="text-[16px] font-semibold">Select a workspace</h2>
              {workspaces.map((ws) => (
                <button
                  key={ws.tenant_id}
                  type="button"
                  onClick={() => void onSelectWorkspace(ws.tenant_slug)}
                  className="flex w-full items-center justify-between rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3 text-left hover:bg-[var(--karya-bg-subtle)]"
                >
                  <div>
                    <p className="text-[16px] leading-6 font-medium">
                      {ws.tenant_name}
                    </p>
                    <p className="font-mono karya-caption text-[var(--karya-text-muted)]">
                      {ws.tenant_slug}
                    </p>
                  </div>
                  <span className="karya-caption font-medium text-[var(--karya-brand)]">
                    Open
                  </span>
                </button>
              ))}
            </div>
          )}

          {(step === "mfa" || step === "enroll_mfa") && (
            <form onSubmit={onVerifyMfa} className="space-y-4">
              {step === "enroll_mfa" && mfaSecret && (
                <div className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-info-border)] bg-[var(--karya-info-bg)] p-3 text-[16px] leading-6 text-[var(--karya-info-fg)]">
                  <p className="font-medium">Mandatory Role MFA Enrollment</p>
                  <p className="mt-1">
                    Add this secret key to your authenticator app (Google
                    Authenticator / 1Password):
                  </p>
                  <p className="mt-2 break-all rounded bg-[var(--karya-glass-2-fill)] p-2 font-mono karya-caption text-[var(--karya-text-primary)]">
                    {mfaSecret}
                  </p>
                  {mfaUri && (
                    <p className="mt-1 break-all karya-caption opacity-80">
                      URI: {mfaUri}
                    </p>
                  )}
                  <p className="mt-2">
                    Keep this screen open until the code is accepted. Signing in
                    again creates a new key, and the previous key will stop
                    working.
                  </p>
                </div>
              )}

              <Input
                label="6-Digit Authenticator Code"
                inputMode="numeric"
                maxLength={6}
                required
                placeholder="123456"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
              />
              <Button
                type="submit"
                size="lg"
                className="w-full"
                loading={mfaBusy}
              >
                Verify &amp; Sign In
              </Button>
              {step === "enroll_mfa" && (
                <button
                  type="button"
                  onClick={restartSignIn}
                  className="w-full text-center karya-caption font-medium text-[var(--karya-brand)] hover:underline"
                >
                  Sign in again to start over
                </button>
              )}
            </form>
          )}

          {step === "change_password" && (
            <form onSubmit={onChangeTemporaryPassword} className="space-y-4">
              <h2 className="text-[16px] font-semibold">Set a new password</h2>
              <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                This account is using a temporary password. Choose a new
                password before continuing.
              </p>
              <Input
                label="New Password"
                type="password"
                required
                minLength={12}
                autoComplete="new-password"
                helperText="Minimum 12 characters, with letters and numbers. The temporary password cannot be reused."
                value={changedPassword}
                onChange={(e) => setChangedPassword(e.target.value)}
              />
              <Button
                type="submit"
                size="lg"
                className="w-full"
                loading={resetBusy}
              >
                Update Password
              </Button>
            </form>
          )}

          {step === "forgot_password" && (
            <form onSubmit={onRequestPasswordReset} className="space-y-4">
              <h2 className="text-[16px] font-semibold">Reset your password</h2>
              <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                Enter your work email address to receive a 15-minute password
                reset code.
              </p>
              <Input
                label="Work Email"
                type="email"
                required
                placeholder="founder@acmeservices.in"
                value={resetEmail}
                onChange={(e) => setResetEmail(e.target.value)}
              />
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  className="flex-1"
                  onClick={() => {
                    setServerError(null);
                    setStep("credentials");
                  }}
                >
                  Back
                </Button>
                <Button type="submit" className="flex-1" loading={resetBusy}>
                  Send Reset Code
                </Button>
              </div>
            </form>
          )}

          {step === "reset_password" && (
            <form onSubmit={onConfirmPasswordReset} className="space-y-4">
              <h2 className="text-[16px] font-semibold">Set a new password</h2>
              {resetNotice && (
                <p className="rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] p-2.5 karya-caption text-[var(--karya-text-secondary)]">
                  {resetNotice}
                </p>
              )}
              <Input
                label="Reset Code"
                required
                placeholder="Paste reset code"
                value={resetCode}
                onChange={(e) => setResetCode(e.target.value)}
              />
              <Input
                label="New Password"
                type="password"
                required
                minLength={12}
                helperText="Minimum 12 characters, with letters and numbers. All active sessions will be re-authenticated."
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
              />
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  className="flex-1"
                  onClick={() => {
                    setServerError(null);
                    setStep("credentials");
                  }}
                >
                  Cancel
                </Button>
                <Button type="submit" className="flex-1" loading={resetBusy}>
                  Update Password
                </Button>
              </div>
            </form>
          )}
        </Card>

        <p className="text-center text-[16px] leading-6 text-[var(--karya-text-secondary)]">
          <Link
            href="/login"
            className="font-medium text-[var(--karya-brand)] hover:underline"
          >
            Choose a different sign-in
          </Link>
        </p>
      </div>
    </main>
  );
}
