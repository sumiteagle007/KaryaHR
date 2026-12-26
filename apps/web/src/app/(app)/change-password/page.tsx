"use client";

import { AppShell } from "@/components/layout/app-shell";
import { ChangePasswordForm } from "@/components/auth/change-password-form";
import { PageHeader, PageShell } from "@/components/ui/page-header";

export default function ChangePasswordPage() {
  return (
    <AppShell>
      <PageShell>
        <PageHeader
          title="Change password"
          description="Enter your current password, then choose a new password. You stay signed in after a successful change."
        />
        <ChangePasswordForm />
      </PageShell>
    </AppShell>
  );
}
