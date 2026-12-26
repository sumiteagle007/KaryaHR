"use client";

import { ChangePasswordForm } from "@/components/auth/change-password-form";
import { PageHeader, PageShell } from "@/components/ui/page-header";

export default function PlatformChangePasswordPage() {
  return (
    <PageShell>
      <PageHeader
        title="Change password"
        description="Enter your current password, then choose a new password. You stay signed in after a successful change."
      />
      <ChangePasswordForm />
    </PageShell>
  );
}
