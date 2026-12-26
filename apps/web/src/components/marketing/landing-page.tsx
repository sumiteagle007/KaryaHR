import Link from "next/link";
import { ArrowRight, Building2, LockKeyhole, ShieldCheck, Users } from "lucide-react";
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
    <div className="min-h-screen bg-[#12082a] text-white">
      <div className="relative overflow-hidden">
        <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,_rgba(99,102,241,0.35),_transparent_42%),radial-gradient(circle_at_80%_20%,_rgba(34,211,238,0.22),_transparent_36%),linear-gradient(180deg,_#1b0b3a_0%,_#12082a_55%,_#0b0618_100%)]" />
        <div className="pointer-events-none absolute -right-24 top-24 h-72 w-[42rem] rotate-[-18deg] rounded-full bg-gradient-to-r from-cyan-300/0 via-cyan-300/40 to-indigo-400/0 blur-2xl" />
        <div className="pointer-events-none absolute -left-16 bottom-0 h-56 w-[36rem] rotate-[12deg] rounded-full bg-gradient-to-r from-violet-500/0 via-fuchsia-400/25 to-cyan-300/0 blur-2xl" />

        <header className="relative z-10 mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-5 py-5 sm:px-8">
          <span className="rounded-2xl bg-white px-3 py-1.5 shadow-lg shadow-indigo-950/20">
            <KaryaLogo href="/" priority className="h-9 sm:h-10" />
          </span>
          <nav className="flex items-center gap-2 sm:gap-3">
            <Link
              href="/login/employee"
              className="whitespace-nowrap rounded-full px-3 py-2 text-sm font-medium text-white/85 hover:bg-white/10 hover:text-white sm:px-4"
            >
              Employee login
            </Link>
            <Link
              href="/login/platform"
              className="whitespace-nowrap rounded-full px-3 py-2 text-sm font-medium text-white/85 hover:bg-white/10 hover:text-white sm:px-4"
            >
              Platform owner login
            </Link>
            <Link
              href="/signup"
              className="whitespace-nowrap rounded-full bg-white px-3 py-2 text-sm font-semibold text-[#2e1065] shadow-lg shadow-indigo-950/30 hover:bg-cyan-50 sm:px-4"
            >
              Start a workspace
            </Link>
          </nav>
        </header>

        <section className="relative z-10 mx-auto grid max-w-6xl gap-10 px-5 pb-20 pt-10 sm:px-8 lg:grid-cols-[1.15fr_0.85fr] lg:items-center lg:pt-16">
          <div>
            <p className="text-sm font-medium uppercase tracking-[0.22em] text-cyan-200/90">
              Complete HRMS solutions
            </p>
            <h1 className="mt-4 max-w-xl text-4xl font-semibold tracking-tight text-white sm:text-5xl lg:text-[3.4rem] lg:leading-[1.08]">
              Transforming HR for a Smarter Tomorrow
            </h1>
            <p className="mt-5 max-w-xl text-base leading-7 text-indigo-100/85 sm:text-lg">
              KaryaHR brings hiring-to-exit people operations, attendance, leave, and India payroll
              into one secure workspace for growing companies.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <Link
                href="/signup"
                className="inline-flex items-center justify-center gap-2 rounded-full bg-cyan-300 px-5 py-3 text-sm font-semibold text-[#1e1b4b] hover:bg-cyan-200"
              >
                Create your workspace
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link
                href="/login/employee"
                className="inline-flex items-center justify-center rounded-full border border-white/20 bg-white/5 px-5 py-3 text-sm font-semibold text-white hover:bg-white/10"
              >
                Employee login
              </Link>
              <Link
                href="/login/platform"
                className="inline-flex items-center justify-center rounded-full border border-white/20 bg-white/5 px-5 py-3 text-sm font-semibold text-white hover:bg-white/10"
              >
                Platform owner login
              </Link>
            </div>
          </div>

          <div className="rounded-[28px] border border-white/10 bg-white/5 p-6 shadow-2xl shadow-indigo-950/40 backdrop-blur-md">
            <p className="text-sm font-medium text-cyan-100">Sign in to KaryaHR</p>
            <div className="mt-5 space-y-3">
              <Link
                href="/login/platform"
                className="block rounded-2xl bg-white/5 px-4 py-3 hover:bg-white/10"
              >
                <p className="text-sm font-semibold text-white">Platform owner login</p>
                <p className="mt-1 text-sm leading-6 text-indigo-50/90">
                  Open the Platform Console. No workspace slug is required.
                </p>
              </Link>
              <Link
                href="/login/employee"
                className="block rounded-2xl bg-white/5 px-4 py-3 hover:bg-white/10"
              >
                <p className="text-sm font-semibold text-white">Employee login</p>
                <p className="mt-1 text-sm leading-6 text-indigo-50/90">
                  Sign in to a company workspace. Workspace slug is required.
                </p>
              </Link>
            </div>
          </div>
        </section>
      </div>

      <section className="bg-[#f7f5ff] px-5 py-16 text-slate-900 sm:px-8">
        <div className="mx-auto max-w-6xl">
          <h2 className="text-2xl font-semibold tracking-tight sm:text-3xl">A calmer operating system for HR</h2>
          <p className="mt-3 max-w-2xl text-slate-600">
            The public site stays separate from employee data. Sign in to open your workspace.
          </p>
          <div className="mt-10 grid gap-4 md:grid-cols-2">
            {pillars.map((pillar) => {
              const Icon = pillar.icon;
              return (
                <article
                  key={pillar.title}
                  className="rounded-3xl border border-indigo-100 bg-white p-6 shadow-sm"
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-700">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 text-lg font-semibold">{pillar.title}</h3>
                  <p className="mt-2 text-sm leading-6 text-slate-600">{pillar.body}</p>
                </article>
              );
            })}
          </div>
        </div>
      </section>

      <footer className="border-t border-white/10 bg-[#0b0618] px-5 py-8 text-sm text-indigo-100/70 sm:px-8">
        <div className="mx-auto flex max-w-6xl flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <span className="inline-flex rounded-xl bg-white px-2.5 py-1">
            <KaryaLogo href="/" className="h-8" />
          </span>
          <p>© {new Date().getFullYear()} KaryaHR. Complete HRMS solutions.</p>
        </div>
      </footer>
    </div>
  );
}
