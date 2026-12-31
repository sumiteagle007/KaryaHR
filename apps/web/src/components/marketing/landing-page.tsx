import Link from "next/link";
import { Building2, LockKeyhole, ShieldCheck, Users } from "lucide-react";
import { KaryaLogo } from "@/components/brand/logo";

const pillars = [
  {
    icon: Users,
    title: "People operations in one workspace",
    body: "Employee records, attendance, leave, ESS, and approvals stay connected to the same organization structure.",
  },
  {
    icon: Building2,
    title: "Built for Indian SMEs",
    body: "Branches, departments, India leave defaults, and payroll workflows designed around how growing companies actually run.",
  },
  {
    icon: ShieldCheck,
    title: "Role-scoped access",
    body: "Every workspace is tenant-isolated. Managers and employees see the records their role is allowed to see.",
  },
  {
    icon: LockKeyhole,
    title: "Session security",
    body: "Short-lived access tokens, rotating refresh sessions, and MFA for privileged roles protect payroll and people data.",
  },
];

export function LandingPage() {
  return (
    <div className="min-h-screen bg-[var(--karya-bg-canvas)] text-[var(--karya-text-primary)]">
      <div className="relative overflow-hidden">
        <header className="relative z-10 mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-6 md:px-6">
          <KaryaLogo href="/" priority className="h-10" />
          <nav className="flex items-center gap-2">
            <Link
              href="/login/employee"
              className="inline-flex min-h-12 items-center whitespace-nowrap rounded-[var(--karya-radius-sm)] px-4 text-[16px] leading-6 font-medium text-[var(--karya-text-secondary)] hover:bg-[var(--karya-glass-1-fill-hover)] hover:text-[var(--karya-text-primary)] md:min-h-10"
            >
              Employee login
            </Link>
            <Link
              href="/login/platform"
              className="inline-flex min-h-12 items-center whitespace-nowrap rounded-[var(--karya-radius-sm)] px-4 text-[16px] leading-6 font-medium text-[var(--karya-text-secondary)] hover:bg-[var(--karya-glass-1-fill-hover)] hover:text-[var(--karya-text-primary)] md:min-h-10"
            >
              Platform owner login
            </Link>
          </nav>
        </header>

        <section className="relative z-10 mx-auto grid max-w-6xl gap-8 px-4 pb-16 pt-8 md:px-6 lg:grid-cols-12 lg:items-center lg:gap-6 lg:pt-16">
          <div className="lg:col-span-7">
            <p className="karya-caption uppercase text-[var(--karya-brand)]">
              Complete HRMS solutions
            </p>
            <h1 className="karya-page-title mt-4 max-w-xl text-[var(--karya-text-primary)]">
              Transforming HR for a Smarter Tomorrow
            </h1>
            <p className="mt-4 max-w-xl text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              KaryaHR brings hiring-to-exit people operations, attendance,
              leave, and India payroll into one secure workspace for growing
              companies.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <Link
                href="/login/employee"
                className="inline-flex min-h-12 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-solid)] px-6 text-[16px] leading-6 font-medium text-white hover:bg-[var(--karya-brand-hover)]"
              >
                Employee login
              </Link>
              <Link
                href="/login/platform"
                className="karya-glass-1 inline-flex min-h-12 items-center justify-center rounded-[var(--karya-radius-sm)] px-6 text-[16px] leading-6 font-medium text-[var(--karya-text-primary)]"
              >
                Platform owner login
              </Link>
            </div>
          </div>

          <div className="karya-glass-1 rounded-[var(--karya-radius-lg)] p-6 lg:col-span-5">
            <p className="text-[16px] leading-6 font-medium text-[var(--karya-text-secondary)]">
              Sign in to KaryaHR
            </p>
            <div className="mt-6 space-y-3">
              <Link
                href="/login/platform"
                className="karya-glass-1 block rounded-[var(--karya-radius-md)] px-4 py-4"
              >
                <p className="text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
                  Platform owner login
                </p>
                <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  Open the Platform Console. No workspace slug is required.
                </p>
              </Link>
              <Link
                href="/login/employee"
                className="karya-glass-1 block rounded-[var(--karya-radius-md)] px-4 py-4"
              >
                <p className="text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
                  Employee login
                </p>
                <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  Sign in to a company workspace. Workspace slug is required.
                </p>
              </Link>
            </div>
          </div>
        </section>
      </div>

      <section className="px-4 py-16 md:px-6">
        <div className="mx-auto max-w-6xl">
          <h2 className="karya-title">A calmer operating system for HR</h2>
          <p className="mt-3 max-w-2xl text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            The public site stays separate from employee data. Sign in to open
            your workspace.
          </p>
          <div className="mt-8 grid gap-4 md:grid-cols-2 md:gap-6">
            {pillars.map((pillar) => {
              const Icon = pillar.icon;
              return (
                <article
                  key={pillar.title}
                  className="karya-glass-1 rounded-[var(--karya-radius-md)] p-6"
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-[var(--karya-radius-sm)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]">
                    <Icon
                      className="h-5 w-5"
                      strokeWidth={1.5}
                      aria-hidden="true"
                    />
                  </div>
                  <h3 className="karya-title mt-4">{pillar.title}</h3>
                  <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                    {pillar.body}
                  </p>
                </article>
              );
            })}
          </div>
        </div>
      </section>

      <footer className="border-t border-[var(--karya-border-default)] px-4 py-8 md:px-6">
        <div className="mx-auto flex max-w-6xl flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <KaryaLogo href="/" className="h-8" />
          <p className="karya-caption text-[var(--karya-text-muted)]">
            © {new Date().getFullYear()} KaryaHR. Complete HRMS solutions.
          </p>
        </div>
      </footer>
    </div>
  );
}
