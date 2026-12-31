import Link from "next/link";
import { Building2, ShieldCheck } from "lucide-react";
import { KaryaLogo } from "@/components/brand/logo";
import { Card } from "@/components/ui/card";

export function LoginChooser({
  heading = "Sign in to KaryaHR",
  description = "Choose Platform owner login or Employee login.",
}: {
  heading?: string;
  description?: string;
}) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--karya-bg-canvas)] px-4 py-12">
      <div className="w-full max-w-lg space-y-6">
        <div className="text-center">
          <div className="flex justify-center">
            <KaryaLogo href="/" priority className="h-12" />
          </div>
          <h1 className="karya-page-title mt-4 text-[var(--karya-text-primary)]">
            {heading}
          </h1>
          <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            {description}
          </p>
        </div>

        <div className="grid gap-3">
          <Link href="/login/platform" className="block">
            <Card className="transition-[border-color,background-color] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:border-[var(--karya-brand)]">
              <div className="flex items-start gap-3">
                <span className="mt-1 flex h-10 w-10 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]">
                  <ShieldCheck
                    className="h-5 w-5"
                    strokeWidth={1.5}
                    aria-hidden="true"
                  />
                </span>
                <div>
                  <p className="text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
                    Platform owner login
                  </p>
                  <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    Open the Platform Console. No workspace slug is required.
                  </p>
                </div>
              </div>
            </Card>
          </Link>
          <Link href="/login/employee" className="block">
            <Card className="transition-[border-color,background-color] duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:border-[var(--karya-brand)]">
              <div className="flex items-start gap-3">
                <span className="mt-1 flex h-10 w-10 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]">
                  <Building2
                    className="h-5 w-5"
                    strokeWidth={1.5}
                    aria-hidden="true"
                  />
                </span>
                <div>
                  <p className="text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
                    Employee login
                  </p>
                  <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    Sign in to a company workspace. Workspace slug is required.
                  </p>
                </div>
              </div>
            </Card>
          </Link>
        </div>
      </div>
    </main>
  );
}
