"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Plus, Receipt } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface ExpenseCategory {
  id: string;
  code: string;
  name: string;
  max_per_claim: string | null;
  max_monthly: string | null;
  receipt_required_above: string;
}

interface ExpenseClaimRow {
  id: string;
  claim_number: string;
  emp_code: string;
  emp_name: string;
  total_amount: string;
  approved_amount: string;
  status: string;
  payout_mode: string;
  policy_warnings: string[];
  remarks: string | null;
  items: Array<{
    id: string;
    expense_date: string;
    amount: string;
    approved_amount: string;
    description: string;
    is_duplicate_flagged: boolean;
  }>;
}

const expTone: Record<string, BadgeTone> = {
  submitted: "warning",
  manager_approved: "info",
  finance_verified: "success",
  paid: "success",
  rejected: "danger",
};

export default function ExpensesPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canApprove = Boolean(me?.permissions.includes("expense.approve"));
  const isFinance = Boolean(
    me?.permissions.includes("expense.approve") &&
    me?.sensitive_flags.includes("payroll.run.view"),
  );
  const canCreateCat = Boolean(me?.permissions.includes("org.edit"));

  const [submitOpen, setSubmitOpen] = React.useState(false);
  const [catOpen, setCatOpen] = React.useState(false);
  const [selectedClaim, setSelectedClaim] =
    React.useState<ExpenseClaimRow | null>(null);

  // Claim form
  const [categoryId, setCategoryId] = React.useState("");
  const [expDate, setExpDate] = React.useState("2026-12-17");
  const [amount, setAmount] = React.useState("");
  const [desc, setDesc] = React.useState("");
  const [receiptKey, setReceiptKey] = React.useState("");

  // Category form
  const [catCode, setCatCode] = React.useState("");
  const [catName, setCatName] = React.useState("");
  const [catMaxClaim, setCatMaxClaim] = React.useState("5000");
  const [catMaxMonth, setCatMaxMonth] = React.useState("15000");

  const catsQ = useQuery({
    queryKey: ["expenses", "categories", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<ExpenseCategory[]>("/expenses/categories", { token }),
  });

  React.useEffect(() => {
    if (!categoryId && catsQ.data && catsQ.data.length > 0) {
      setCategoryId(catsQ.data[0].id);
    }
  }, [catsQ.data, categoryId]);

  const claimsQ = useQuery({
    queryKey: ["expenses", "claims", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<ExpenseClaimRow[]>("/expenses/claims", { token }),
  });

  const createCatMut = useMutation({
    mutationFn: () =>
      apiFetch("/expenses/categories", {
        method: "POST",
        token,
        body: JSON.stringify({
          code: catCode,
          name: catName,
          max_per_claim: catMaxClaim || null,
          max_monthly: catMaxMonth || null,
          receipt_required_above: "500.00",
          hard_block_over_limit: false,
        }),
      }),
    onSuccess: () => {
      setCatOpen(false);
      setCatCode("");
      setCatName("");
      void queryClient.invalidateQueries({
        queryKey: ["expenses", "categories"],
      });
      pushToast({ tone: "success", title: "Expense category created." });
    },
  });

  const submitClaimMut = useMutation({
    mutationFn: () =>
      apiFetch<ExpenseClaimRow>("/expenses/claims", {
        method: "POST",
        token,
        body: JSON.stringify({
          items: [
            {
              category_id: categoryId,
              expense_date: expDate,
              amount,
              description: desc,
              receipt_s3_key: receiptKey || null,
            },
          ],
        }),
      }),
    onSuccess: () => {
      setSubmitOpen(false);
      setAmount("");
      setDesc("");
      setReceiptKey("");
      void queryClient.invalidateQueries({ queryKey: ["expenses", "claims"] });
      pushToast({
        tone: "success",
        title: "Expense claim submitted for approval.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Expense submission failed.",
      });
    },
  });

  const mgrMut = useMutation({
    mutationFn: (params: { id: string; decision: "approve" | "reject" }) =>
      apiFetch<ExpenseClaimRow>(
        `/expenses/claims/${params.id}/manager-decision`,
        {
          method: "POST",
          token,
          body: JSON.stringify({ decision: params.decision }),
        },
      ),
    onSuccess: (updated) => {
      setSelectedClaim(updated);
      void queryClient.invalidateQueries({ queryKey: ["expenses", "claims"] });
      pushToast({
        tone: "success",
        title: `Claim ${formatLabel(updated.status)}.`,
      });
    },
  });

  const finMut = useMutation({
    mutationFn: (params: { id: string; payoutMode: "payroll" | "off_cycle" }) =>
      apiFetch<ExpenseClaimRow>(
        `/expenses/claims/${params.id}/finance-verify`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            decision: "verify",
            payout_mode: params.payoutMode,
          }),
        },
      ),
    onSuccess: (updated) => {
      setSelectedClaim(updated);
      void queryClient.invalidateQueries({ queryKey: ["expenses", "claims"] });
      pushToast({
        tone: "success",
        title:
          updated.payout_mode === "payroll"
            ? "Verified & auto-queued into Monthly Payroll."
            : "Verified for Off-Cycle NEFT payout.",
      });
    },
  });

  const cols: DataColumn<ExpenseClaimRow>[] = [
    {
      key: "no",
      header: "Claim #",
      render: (r) => (
        <span className="font-mono karya-caption">{r.claim_number}</span>
      ),
    },
    {
      key: "emp",
      header: "Employee",
      render: (r) => <span className="font-medium">{r.emp_name}</span>,
    },
    {
      key: "total",
      header: "Claimed",
      align: "right",
      render: (r) => <span className="tabular-nums">₹{r.total_amount}</span>,
    },
    {
      key: "approved",
      header: "Approved",
      align: "right",
      render: (r) => (
        <span className="tabular-nums font-medium">₹{r.approved_amount}</span>
      ),
    },
    {
      key: "mode",
      header: "Payout",
      render: (r) => formatLabel(r.payout_mode),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={expTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <PageHeader
            title="Expenses"
            description="Submit claims, review policy limits, and track reimbursement."
          />
          <div className="flex gap-2">
            {canCreateCat && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setCatOpen(true)}
              >
                <Plus className="h-4 w-4" />
                <span>Add Category</span>
              </Button>
            )}
            <Button size="sm" onClick={() => setSubmitOpen(true)}>
              <Receipt className="h-4 w-4" />
              <span>Submit Claim</span>
            </Button>
          </div>
        </div>

        {(catsQ.data ?? []).length > 0 && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {(catsQ.data ?? []).map((c) => (
              <Card key={c.id} className="p-3.5 text-[16px] leading-6">
                <div className="font-semibold">
                  {c.name} ({c.code})
                </div>
                <div className="mt-1 tabular-nums karya-caption text-[var(--karya-text-secondary)]">
                  Per-Claim Cap:{" "}
                  {c.max_per_claim ? `₹${c.max_per_claim}` : "No cap"} •
                  Monthly: {c.max_monthly ? `₹${c.max_monthly}` : "No cap"}
                </div>
              </Card>
            ))}
          </div>
        )}

        <DataTable
          columns={cols}
          rows={claimsQ.data ?? []}
          rowKey={(r) => r.id}
          isLoading={claimsQ.isLoading}
          onRowClick={(r) => setSelectedClaim(r)}
          emptyTitle="No expense claims yet"
          emptyDescription="Submit an expense claim with receipt details to start the approval workflow."
        />
      </div>

      <Drawer
        open={catOpen}
        onClose={() => setCatOpen(false)}
        title="Create Expense Category"
      >
        <div className="space-y-4">
          <Input
            label="Code"
            required
            placeholder="TRAVEL"
            value={catCode}
            onChange={(e) => setCatCode(e.target.value)}
          />
          <Input
            label="Name"
            required
            placeholder="Client Travel"
            value={catName}
            onChange={(e) => setCatName(e.target.value)}
          />
          <Input
            label="Max Per Claim (INR)"
            type="number"
            value={catMaxClaim}
            onChange={(e) => setCatMaxClaim(e.target.value)}
          />
          <Input
            label="Max Monthly Cap (INR)"
            type="number"
            value={catMaxMonth}
            onChange={(e) => setCatMaxMonth(e.target.value)}
          />
          <Button
            loading={createCatMut.isPending}
            onClick={() => createCatMut.mutate()}
          >
            Save Category
          </Button>
        </div>
      </Drawer>

      <Drawer
        open={submitOpen}
        onClose={() => setSubmitOpen(false)}
        title="Submit Expense Claim"
      >
        <div className="space-y-4">
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Category
            </label>
            <select
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              {(catsQ.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>
          <Input
            label="Expense Date"
            type="date"
            required
            value={expDate}
            onChange={(e) => setExpDate(e.target.value)}
          />
          <Input
            label="Amount (INR)"
            type="number"
            required
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
          <Input
            label="Description"
            required
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
          />
          <Input
            label="Receipt S3 Key / Reference"
            placeholder="receipts/dec-flight-001.pdf"
            value={receiptKey}
            onChange={(e) => setReceiptKey(e.target.value)}
          />
          <Button
            loading={submitClaimMut.isPending}
            onClick={() => submitClaimMut.mutate()}
          >
            Submit Expense Claim
          </Button>
        </div>
      </Drawer>

      <Drawer
        open={Boolean(selectedClaim)}
        onClose={() => setSelectedClaim(null)}
        title={
          selectedClaim
            ? `${selectedClaim.claim_number} — ${selectedClaim.emp_name}`
            : "Claim"
        }
        width="lg"
      >
        {selectedClaim && (
          <div className="space-y-4">
            {selectedClaim.policy_warnings.length > 0 && (
              <div className="rounded border border-[var(--karya-warning-border)] bg-[var(--karya-warning-bg)] p-3 karya-caption text-[var(--karya-warning-fg)]">
                <div className="font-semibold">
                  Policy &amp; Duplicate Guardrail Alerts
                </div>
                {selectedClaim.policy_warnings.map((w) => (
                  <div key={w} className="mt-1 font-mono">
                    {w}
                  </div>
                ))}
              </div>
            )}
            <div className="space-y-2">
              {selectedClaim.items.map((it) => (
                <div
                  key={it.id}
                  className="flex items-center justify-between border-b border-[var(--karya-border-default)] py-2 text-[16px] leading-6"
                >
                  <div>
                    <div className="font-medium">{it.description}</div>
                    <div className="karya-caption text-[var(--karya-text-muted)]">
                      {it.expense_date}{" "}
                      {it.is_duplicate_flagged ? "• DUPLICATE FLAGGED" : ""}
                    </div>
                  </div>
                  <span className="tabular-nums font-medium">₹{it.amount}</span>
                </div>
              ))}
            </div>
            <div className="flex flex-wrap gap-2 pt-2">
              {canApprove && selectedClaim.status === "submitted" && (
                <>
                  <Button
                    loading={mgrMut.isPending}
                    onClick={() =>
                      mgrMut.mutate({
                        id: selectedClaim.id,
                        decision: "approve",
                      })
                    }
                  >
                    <CheckCircle2 className="h-4 w-4" />
                    <span>Manager Approve</span>
                  </Button>
                  <Button
                    variant="destructive"
                    loading={mgrMut.isPending}
                    onClick={() =>
                      mgrMut.mutate({
                        id: selectedClaim.id,
                        decision: "reject",
                      })
                    }
                  >
                    Reject
                  </Button>
                </>
              )}
              {isFinance && selectedClaim.status === "manager_approved" && (
                <>
                  <Button
                    loading={finMut.isPending}
                    onClick={() =>
                      finMut.mutate({
                        id: selectedClaim.id,
                        payoutMode: "payroll",
                      })
                    }
                  >
                    Finance Verify → Next Payroll
                  </Button>
                  <Button
                    variant="secondary"
                    loading={finMut.isPending}
                    onClick={() =>
                      finMut.mutate({
                        id: selectedClaim.id,
                        payoutMode: "off_cycle",
                      })
                    }
                  >
                    Finance Verify → Off-Cycle Batch
                  </Button>
                </>
              )}
            </div>
          </div>
        )}
      </Drawer>
    </AppShell>
  );
}
