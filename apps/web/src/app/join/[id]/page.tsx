"use client";

import * as React from "react";
import { Suspense } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { apiFetch, ApiError } from "@/lib/api-client";
import { KaryaLogo } from "@/components/brand/logo";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

interface PortalInfo {
  id: string;
  full_name: string;
  email: string;
  expected_doj: string;
  status: string;
}

function PreJoinerJoinForm() {
  const params = useParams<{ id: string }>();
  const search = useSearchParams();
  const tenantId = search.get("tenant") ?? "";
  const tokenFromUrl = search.get("token") ?? "";
  const [token, setToken] = React.useState(tokenFromUrl);

  const [portal, setPortal] = React.useState<PortalInfo | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [submitting, setSubmitting] = React.useState(false);
  const [submitted, setSubmitted] = React.useState(false);
  const [submitError, setSubmitError] = React.useState<string | null>(null);

  const [phone, setPhone] = React.useState("");
  const [pan, setPan] = React.useState("");
  const [aadhaar, setAadhaar] = React.useState("");
  const [bankAccount, setBankAccount] = React.useState("");
  const [bankIfsc, setBankIfsc] = React.useState("");
  const [uan, setUan] = React.useState("");
  const [dpdpConsent, setDpdpConsent] = React.useState(false);

  React.useEffect(() => {
    if (tokenFromUrl) {
      setToken(tokenFromUrl);
      const next = new URLSearchParams(search.toString());
      next.delete("token");
      const suffix = next.toString();
      window.history.replaceState(
        null,
        "",
        suffix
          ? `${window.location.pathname}?${suffix}`
          : window.location.pathname,
      );
    }
  }, [search, tokenFromUrl]);

  React.useEffect(() => {
    if (!params.id || !tenantId || !token) {
      setLoadError(
        "This KYC link is incomplete. Ask HR to resend the invitation.",
      );
      setLoading(false);
      return;
    }
    void apiFetch<PortalInfo>(
      `/onboarding/public/pre-joiners/${params.id}/portal`,
      {
        method: "POST",
        body: JSON.stringify({ tenant_id: tenantId, invite_token: token }),
      },
    )
      .then((data) => {
        setPortal(data);
        if (data.status === "docs_submitted" || data.status === "converted") {
          setSubmitted(true);
        }
      })
      .catch((err: unknown) => {
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "This KYC link could not be opened.",
        );
      })
      .finally(() => setLoading(false));
  }, [params.id, tenantId, token]);

  const onSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    setSubmitError(null);
    try {
      await apiFetch(`/onboarding/public/pre-joiners/${params.id}/kyc`, {
        method: "POST",
        body: JSON.stringify({
          tenant_id: tenantId,
          invite_token: token,
          dpdp_consent: dpdpConsent,
          submitted_data: {
            phone,
            pan,
            aadhaar,
            bank_account: bankAccount,
            bank_ifsc: bankIfsc,
            uan,
          },
        }),
      });
      setSubmitted(true);
    } catch (err) {
      setSubmitError(
        err instanceof ApiError ? err.message : "KYC could not be submitted.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-xl flex-col gap-6 px-4 py-8">
      <KaryaLogo href={null} />
      <div>
        <h1 className="karya-page-title font-semibold tracking-tight">
          Pre-Joiner KYC
        </h1>
        <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
          Submit your identity and bank details so HR can complete onboarding.
        </p>
      </div>

      {loading && <Card>Checking your invitation…</Card>}
      {loadError && <Card>{loadError}</Card>}

      {portal && submitted && (
        <Card>
          <h2 className="text-[16px] font-semibold">KYC received</h2>
          <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            Thank you, {portal.full_name}. HR will review your details before
            your joining date on {portal.expected_doj}.
          </p>
        </Card>
      )}

      {portal && !submitted && !loadError && (
        <Card>
          <p className="mb-4 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            {portal.full_name} · {portal.email} · Expected joining{" "}
            {portal.expected_doj}
          </p>
          <form
            onSubmit={(event) => void onSubmit(event)}
            className="space-y-3"
          >
            <Input
              label="Mobile number"
              required
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
            />
            <Input
              label="PAN"
              required
              value={pan}
              onChange={(e) => setPan(e.target.value.toUpperCase())}
            />
            <Input
              label="Aadhaar"
              required
              value={aadhaar}
              onChange={(e) => setAadhaar(e.target.value)}
            />
            <Input
              label="Bank account number"
              required
              value={bankAccount}
              onChange={(e) => setBankAccount(e.target.value)}
            />
            <Input
              label="IFSC"
              required
              value={bankIfsc}
              onChange={(e) => setBankIfsc(e.target.value.toUpperCase())}
            />
            <Input
              label="UAN (optional)"
              value={uan}
              onChange={(e) => setUan(e.target.value)}
            />
            <label className="flex items-start gap-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              <input
                type="checkbox"
                checked={dpdpConsent}
                onChange={(e) => setDpdpConsent(e.target.checked)}
                required
              />
              <span>
                I consent to KaryaHR storing these KYC details for onboarding
                under the current privacy notice.
              </span>
            </label>
            {submitError && (
              <p className="text-[16px] leading-6 text-[var(--karya-danger-fg)]">
                {submitError}
              </p>
            )}
            <Button type="submit" loading={submitting} disabled={!dpdpConsent}>
              Submit KYC
            </Button>
          </form>
        </Card>
      )}
    </main>
  );
}

export default function PreJoinerJoinPage() {
  return (
    <Suspense
      fallback={
        <main className="p-8 text-[16px] leading-6">
          Checking your invitation…
        </main>
      }
    >
      <PreJoinerJoinForm />
    </Suspense>
  );
}
