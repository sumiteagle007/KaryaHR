"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ShieldAlert } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { KaryaLogo } from "@/components/brand/logo";

const signupSchema = z.object({
  company_name: z.string().min(2, "Company name is required."),
  company_slug: z
    .string()
    .min(2, "Workspace URL slug must be at least 2 characters.")
    .regex(/^[a-z0-9-]+$/, "Use lowercase letters, numbers, and hyphens only."),
  owner_name: z.string().min(2, "Your full name is required."),
  owner_email: z.string().email("Enter a valid email address."),
  password: z.string().min(12, "Password must be at least 12 characters."),
  plan_code: z.enum(["starter", "growth", "scale"]),
  gstin: z.string().optional(),
});

type SignupForm = z.infer<typeof signupSchema>;

export default function SignupPage() {
  const router = useRouter();
  const { setToken } = useAuth();
  const { pushToast } = useToast();
  const [serverError, setServerError] = React.useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<SignupForm>({
    resolver: zodResolver(signupSchema),
    defaultValues: { plan_code: "growth" },
  });

  const onSubmit = async (values: SignupForm) => {
    setServerError(null);
    try {
      const res = await apiFetch<{ access_token: string; tenant_slug: string }>(
        "/platform/signup",
        {
          method: "POST",
          body: JSON.stringify({
            ...values,
            gstin: values.gstin?.trim() || undefined,
          }),
        }
      );
      setToken(res.access_token);
      pushToast({
        tone: "success",
        title: "Workspace created",
        description: `Provisioned ${res.tenant_slug} with 10 default RBAC templates.`,
      });
      router.replace("/dashboard");
    } catch (err) {
      setServerError(
        err instanceof ApiError ? err.message : "Could not complete workspace signup."
      );
    }
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--karya-bg-canvas)] px-4 py-12">
      <div className="w-full max-w-lg space-y-6">
        <div className="text-center">
          <div className="mb-4 flex justify-center">
            <KaryaLogo href="/" priority className="h-12" />
          </div>
          <h1 className="text-[24px] font-semibold tracking-tight text-[var(--karya-text-primary)]">
            Create your KaryaHR workspace
          </h1>
          <p className="mt-1 text-[14px] text-[var(--karya-text-secondary)]">
            14-day trial • Multi-tenant PostgreSQL RLS isolation • India-hosted (Mumbai ap-south-1)
          </p>
        </div>

        <Card>
          {serverError && (
            <div
              role="alert"
              className="mb-4 flex items-start gap-2 rounded-[var(--karya-radius-sm)] border border-[var(--karya-danger-border)] bg-[var(--karya-danger-bg)] p-3 text-[13px] text-[var(--karya-danger-fg)]"
            >
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{serverError}</span>
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
            <div className="grid gap-4 sm:grid-cols-2">
              <Input
                label="Company Legal Name"
                required
                placeholder="Acme Services Pvt Ltd"
                error={errors.company_name?.message}
                {...register("company_name")}
              />
              <Input
                label="Workspace Slug"
                required
                placeholder="acme-india"
                error={errors.company_slug?.message}
                {...register("company_slug")}
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <Input
                label="Owner Full Name"
                required
                placeholder="Sumit Chowdhary"
                error={errors.owner_name?.message}
                {...register("owner_name")}
              />
              <Input
                label="Work Email"
                type="email"
                required
                placeholder="sumit@acme-india.in"
                error={errors.owner_email?.message}
                {...register("owner_email")}
              />
            </div>

            <Input
              label="Password"
              type="password"
              required
              helperText="Minimum 12 characters, with letters and numbers. MFA will be enforced for Owner/Payroll roles."
              error={errors.password?.message}
              {...register("password")}
            />

            <div className="grid gap-4 sm:grid-cols-2">
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="plan_code"
                  className="text-[13px] font-medium text-[var(--karya-text-primary)]"
                >
                  Subscription Plan
                </label>
                <select
                  id="plan_code"
                  className="h-10 w-full truncate rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[14px]"
                  {...register("plan_code")}
                >
                  <option value="starter">Starter — ₹1,999/mo (+₹69/emp)</option>
                  <option value="growth">Growth — ₹3,999/mo (+₹99/emp)</option>
                  <option value="scale">Scale — ₹6,999/mo (+₹149/emp)</option>
                </select>
              </div>
              <Input label="Company GSTIN (Optional)" placeholder="27AAACA1234A1Z5" {...register("gstin")} />
            </div>

            <Button type="submit" size="lg" className="w-full" loading={isSubmitting}>
              Provision Workspace
            </Button>
          </form>
        </Card>

        <p className="text-center text-[13px] text-[var(--karya-text-secondary)]">
          Already have a workspace?{" "}
          <Link href="/login/employee" className="font-medium text-[var(--karya-brand)] hover:underline">
            Employee login
          </Link>
        </p>
      </div>
    </main>
  );
}
