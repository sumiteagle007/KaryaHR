"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Award,
  CheckCircle2,
  FileDown,
  MessageSquarePlus,
  Plus,
  Sparkles,
  Star,
  Target,
  TrendingUp,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface DesignationOption {
  id: string;
  name: string;
  code: string;
}

interface CycleRow {
  id: string;
  legal_entity_id: string;
  code: string;
  name: string;
  cycle_type: string;
  period_start: string;
  period_end: string;
  self_review_due_date: string | null;
  manager_review_due_date: string | null;
  rating_scale_max: number;
  rating_bands: Array<{
    min: string;
    max: string;
    code: string;
    label: string;
  }>;
  status: string;
  enrolled_count: number;
  created_at: string;
}

interface GoalRow {
  id: string;
  cycle_id: string;
  employee_id: string;
  emp_code: string;
  emp_name: string;
  dept_id: string | null;
  title: string;
  description: string | null;
  category: string;
  metric_unit: string;
  target_value: string;
  achieved_value: string;
  progress_pct: string;
  weightage: string;
  self_rating: string | null;
  manager_rating: string | null;
  status: string;
  created_at: string;
}

interface FeedbackNoteRow {
  id: string;
  review_id: string;
  author_membership_id: string;
  feedback_type: string;
  rating: string | null;
  strengths: string | null;
  improvements: string | null;
  created_at: string;
}

interface AppraisalRow {
  id: string;
  cycle_id: string;
  cycle_code: string;
  cycle_name: string;
  rating_scale_max: number;
  employee_id: string;
  emp_code: string;
  emp_name: string;
  status: string;
  weighted_goal_score: string | null;
  self_rating: string | null;
  self_achievements: string | null;
  self_challenges: string | null;
  self_submitted_at: string | null;
  manager_rating: string | null;
  manager_feedback: string | null;
  manager_submitted_at: string | null;
  calibrated_rating: string | null;
  final_band_code: string | null;
  calibration_notes: string | null;
  promotion_recommended: boolean;
  recommended_designation_id: string | null;
  increment_pct: string | null;
  proposed_annual_ctc: string | null;
  comp_effective_from: string | null;
  comp_revision_applied: boolean;
  comp_history_id: string | null;
  released_at: string | null;
  employee_acknowledged_at: string | null;
  feedback_notes: FeedbackNoteRow[];
}

const pmsTone: Record<string, BadgeTone> = {
  draft: "neutral",
  goal_setting: "info",
  review_open: "warning",
  calibration: "warning",
  published: "success",
  closed: "neutral",
  active: "info",
  completed: "success",
  cancelled: "neutral",
  pending_self: "warning",
  pending_manager: "warning",
  pending_calibration: "info",
  calibrated: "info",
  released: "success",
  outstanding: "success",
  exceeds_expectations: "info",
  meets_expectations: "neutral",
  needs_improvement: "warning",
  unsatisfactory: "danger",
};

const NEXT_CYCLE_STATUS: Record<string, string | undefined> = {
  draft: "goal_setting",
  goal_setting: "review_open",
  review_open: "calibration",
  calibration: "published",
  published: "closed",
};

export default function PerformancePage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canManageCycles = Boolean(
    me?.permissions.includes("performance.cycle.manage"),
  );
  const canSelf = Boolean(me?.permissions.includes("performance.self"));
  const canManagerEdit = Boolean(
    me?.permissions.includes("performance.edit") &&
    me?.role_codes.some((c) => c !== "employee"),
  );
  const canCalibrate = Boolean(me?.permissions.includes("performance.approve"));
  const canFeedback = Boolean(
    me?.permissions.includes("performance.feedback") ||
    canManagerEdit ||
    canCalibrate,
  );
  const canViewComp = Boolean(
    me?.sensitive_flags.includes("emp.compensation.view"),
  );
  const canApplyComp = Boolean(
    canCalibrate &&
    canViewComp &&
    me?.permissions.includes("emp.compensation.create"),
  );

  const [tab, setTab] = React.useState<string>("goals");
  const [selectedCycleId, setSelectedCycleId] = React.useState<string>("");

  // Drawers
  const [cycleDrawerOpen, setCycleDrawerOpen] = React.useState(false);
  const [goalDrawerOpen, setGoalDrawerOpen] = React.useState(false);
  const [progressGoal, setProgressGoal] = React.useState<GoalRow | null>(null);
  const [selectedReview, setSelectedReview] =
    React.useState<AppraisalRow | null>(null);

  // Cycle form
  const [cycleCode, setCycleCode] = React.useState("CYC-2026-FY");
  const [cycleName, setCycleName] = React.useState(
    "FY 2026-27 Annual Appraisal",
  );
  const [cycleType, setCycleType] = React.useState<
    "quarterly" | "half_yearly" | "annual"
  >("annual");
  const [periodStart, setPeriodStart] = React.useState("2026-04-01");
  const [periodEnd, setPeriodEnd] = React.useState("2027-03-31");
  const [ratingScale, setRatingScale] = React.useState<5 | 10>(5);

  // Goal form
  const [goalEmpId, setGoalEmpId] = React.useState("");
  const [goalTitle, setGoalTitle] = React.useState("");
  const [goalDesc, setGoalDesc] = React.useState("");
  const [goalCategory, setGoalCategory] = React.useState<
    "individual" | "department" | "company"
  >("individual");
  const [goalUnit, setGoalUnit] = React.useState<
    "percentage" | "number" | "currency"
  >("percentage");
  const [goalTarget, setGoalTarget] = React.useState("100");
  const [goalWeight, setGoalWeight] = React.useState("25");

  // Goal progress form
  const [achievedVal, setAchievedVal] = React.useState("0");
  const [goalSelfRating, setGoalSelfRating] = React.useState("");
  const [goalMgrRating, setGoalMgrRating] = React.useState("");

  // Appraisal forms
  const [selfRating, setSelfRating] = React.useState("4.00");
  const [selfAchievements, setSelfAchievements] = React.useState("");
  const [selfChallenges, setSelfChallenges] = React.useState("");

  const [mgrRating, setMgrRating] = React.useState("4.25");
  const [mgrFeedback, setMgrFeedback] = React.useState("");
  const [mgrPromo, setMgrPromo] = React.useState(false);
  const [mgrDesigId, setMgrDesigId] = React.useState("");
  const [mgrIncPct, setMgrIncPct] = React.useState("");

  const [fbType, setFbType] = React.useState<
    "team_lead" | "peer" | "skip_level"
  >("team_lead");
  const [fbRating, setFbRating] = React.useState("4.25");
  const [fbStrengths, setFbStrengths] = React.useState("");
  const [fbImprovements, setFbImprovements] = React.useState("");

  const [calRating, setCalRating] = React.useState("4.25");
  const [calNotes, setCalNotes] = React.useState("");
  const [calPromo, setCalPromo] = React.useState(false);
  const [calDesigId, setCalDesigId] = React.useState("");
  const [calIncPct, setCalIncPct] = React.useState("");
  const [calRelease, setCalRelease] = React.useState(true);
  const [compEffectiveDate, setCompEffectiveDate] =
    React.useState("2027-04-01");

  const cyclesQ = useQuery({
    queryKey: ["performance", "cycles", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<CycleRow[]>("/performance/cycles", { token }),
  });

  React.useEffect(() => {
    if (!selectedCycleId && cyclesQ.data?.[0]) {
      setSelectedCycleId(cyclesQ.data[0].id);
    }
  }, [cyclesQ.data, selectedCycleId]);

  const desigsQ = useQuery({
    queryKey: ["org", "designations", me?.tenant_id],
    enabled: Boolean(token && (canManagerEdit || canCalibrate)),
    queryFn: () =>
      apiFetch<DesignationOption[]>("/org/designations", { token }),
  });

  const goalsQ = useQuery({
    queryKey: ["performance", "goals", me?.tenant_id, selectedCycleId],
    enabled: Boolean(token && tab === "goals"),
    queryFn: () =>
      apiFetch<GoalRow[]>(
        selectedCycleId
          ? `/performance/goals?cycle_id=${encodeURIComponent(selectedCycleId)}`
          : "/performance/goals",
        { token },
      ),
  });

  const reviewsQ = useQuery({
    queryKey: ["performance", "reviews", me?.tenant_id, selectedCycleId],
    enabled: Boolean(token && (tab === "reviews" || Boolean(selectedReview))),
    queryFn: () =>
      apiFetch<AppraisalRow[]>(
        selectedCycleId
          ? `/performance/reviews?cycle_id=${encodeURIComponent(selectedCycleId)}`
          : "/performance/reviews",
        { token },
      ),
  });

  // Mutations
  const createCycleMut = useMutation({
    mutationFn: () =>
      apiFetch<CycleRow>("/performance/cycles", {
        method: "POST",
        token,
        body: JSON.stringify({
          code: cycleCode,
          name: cycleName,
          cycle_type: cycleType,
          period_start: periodStart,
          period_end: periodEnd,
          rating_scale_max: ratingScale,
          auto_enroll_active_employees: true,
        }),
      }),
    onSuccess: (created) => {
      setCycleDrawerOpen(false);
      setSelectedCycleId(created.id);
      void queryClient.invalidateQueries({ queryKey: ["performance"] });
      pushToast({
        tone: "success",
        title: `Cycle ${created.code} launched (${created.enrolled_count} employees enrolled).`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Failed to create cycle.",
      });
    },
  });

  const cycleStatusMut = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      apiFetch<CycleRow>(`/performance/cycles/${id}/status`, {
        method: "POST",
        token,
        body: JSON.stringify({ status }),
      }),
    onSuccess: (updated) => {
      void queryClient.invalidateQueries({
        queryKey: ["performance", "cycles"],
      });
      pushToast({
        tone: "info",
        title: `Cycle ${updated.code} moved to ${formatLabel(updated.status)}.`,
      });
    },
  });

  const createGoalMut = useMutation({
    mutationFn: () =>
      apiFetch<GoalRow>("/performance/goals", {
        method: "POST",
        token,
        body: JSON.stringify({
          cycle_id: selectedCycleId,
          employee_id: goalEmpId.trim() || null,
          title: goalTitle,
          description: goalDesc || null,
          category: goalCategory,
          metric_unit: goalUnit,
          target_value: goalTarget,
          weightage: goalWeight,
        }),
      }),
    onSuccess: (created) => {
      setGoalDrawerOpen(false);
      setGoalTitle("");
      setGoalDesc("");
      void queryClient.invalidateQueries({ queryKey: ["performance"] });
      pushToast({
        tone: "success",
        title: `Goal "${created.title}" (${created.weightage}% weight) saved.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Failed to create goal.",
      });
    },
  });

  const updateProgressMut = useMutation({
    mutationFn: () => {
      if (!progressGoal) throw new Error("No goal selected.");
      return apiFetch<GoalRow>(
        `/performance/goals/${progressGoal.id}/progress`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            achieved_value: achievedVal || "0",
            self_rating: goalSelfRating || null,
            manager_rating: goalMgrRating || null,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setProgressGoal(null);
      void queryClient.invalidateQueries({ queryKey: ["performance"] });
      pushToast({
        tone: "success",
        title: `Goal updated (${updated.progress_pct}% achieved).`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to update goal progress.",
      });
    },
  });

  const selfSubmitMut = useMutation({
    mutationFn: () => {
      if (!selectedReview) throw new Error("No review selected.");
      return apiFetch<AppraisalRow>(
        `/performance/reviews/${selectedReview.id}/self-assessment`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            self_rating: selfRating,
            self_achievements: selfAchievements,
            self_challenges: selfChallenges || null,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setSelectedReview(updated);
      void queryClient.invalidateQueries({
        queryKey: ["performance", "reviews"],
      });
      pushToast({
        tone: "success",
        title:
          "Self-assessment submitted and routed to your Reporting Manager's Task Inbox.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Self-assessment failed.",
      });
    },
  });

  const mgrSubmitMut = useMutation({
    mutationFn: () => {
      if (!selectedReview) throw new Error("No review selected.");
      return apiFetch<AppraisalRow>(
        `/performance/reviews/${selectedReview.id}/manager-evaluation`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            manager_rating: mgrRating,
            manager_feedback: mgrFeedback,
            promotion_recommended: mgrPromo,
            recommended_designation_id: mgrDesigId || null,
            increment_pct: mgrIncPct || null,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setSelectedReview(updated);
      void queryClient.invalidateQueries({
        queryKey: ["performance", "reviews"],
      });
      pushToast({
        tone: "success",
        title: "Manager evaluation submitted for Calibration.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Manager evaluation failed.",
      });
    },
  });

  const feedbackMut = useMutation({
    mutationFn: () => {
      if (!selectedReview) throw new Error("No review selected.");
      return apiFetch<FeedbackNoteRow>(
        `/performance/reviews/${selectedReview.id}/feedback`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            feedback_type: fbType,
            rating: fbRating || null,
            strengths: fbStrengths,
            improvements: fbImprovements || null,
          }),
        },
      );
    },
    onSuccess: () => {
      setFbStrengths("");
      setFbImprovements("");
      void queryClient.invalidateQueries({
        queryKey: ["performance", "reviews"],
      });
      pushToast({
        tone: "success",
        title: "360 / Team-Lead feedback note recorded.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Feedback submission failed.",
      });
    },
  });

  const calibrateMut = useMutation({
    mutationFn: () => {
      if (!selectedReview) throw new Error("No review selected.");
      return apiFetch<AppraisalRow>(
        `/performance/reviews/${selectedReview.id}/calibrate`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            calibrated_rating: calRating,
            calibration_notes: calNotes || null,
            promotion_recommended: calPromo,
            recommended_designation_id: calDesigId || null,
            increment_pct: canViewComp && calIncPct ? calIncPct : null,
            comp_effective_from:
              canViewComp && compEffectiveDate ? compEffectiveDate : null,
            release_to_employee: calRelease,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setSelectedReview(updated);
      void queryClient.invalidateQueries({
        queryKey: ["performance", "reviews"],
      });
      pushToast({
        tone: "success",
        title:
          updated.status === "released"
            ? `Calibrated (${updated.final_band_code}) & released to employee.`
            : `Calibrated (${updated.final_band_code}).`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Calibration failed.",
      });
    },
  });

  const applyCompMut = useMutation({
    mutationFn: () => {
      if (!selectedReview) throw new Error("No review selected.");
      return apiFetch<AppraisalRow>(
        `/performance/reviews/${selectedReview.id}/apply-comp-revision`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            effective_from: compEffectiveDate,
            increment_pct: calIncPct || null,
            apply_promotion_job_change: true,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setSelectedReview(updated);
      void queryClient.invalidateQueries({
        queryKey: ["performance", "reviews"],
      });
      pushToast({
        tone: "success",
        title:
          "Effective-dated EmployeeCompHistory revision (& promotion) applied.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Compensation handoff failed.",
      });
    },
  });

  const ackMut = useMutation({
    mutationFn: (reviewId: string) =>
      apiFetch<AppraisalRow>(`/performance/reviews/${reviewId}/acknowledge`, {
        method: "POST",
        token,
      }),
    onSuccess: (updated) => {
      setSelectedReview(updated);
      void queryClient.invalidateQueries({
        queryKey: ["performance", "reviews"],
      });
      pushToast({ tone: "success", title: "Appraisal acknowledged." });
    },
  });

  const downloadAppraisalPdf = async (reviewId: string, empCode: string) => {
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    const res = await fetch(
      `${base}/performance/reviews/${reviewId}/letter.pdf`,
      {
        headers: { Authorization: `Bearer ${token ?? ""}` },
      },
    );
    if (!res.ok) {
      pushToast({
        tone: "danger",
        title: "Appraisal Letter PDF download failed.",
      });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `appraisal_${empCode}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const myOwnWeightTotal = React.useMemo(() => {
    if (!me?.employee_id) return null;
    const active = (goalsQ.data ?? []).filter(
      (g) => g.employee_id === me.employee_id && g.status !== "cancelled",
    );
    const sum = active.reduce((acc, g) => acc + Number(g.weightage), 0);
    return sum.toFixed(2);
  }, [goalsQ.data, me?.employee_id]);

  const goalColumns: DataColumn<GoalRow>[] = [
    {
      key: "goal",
      header: "KPI / Objective",
      sortable: true,
      sortValue: (r) => r.title,
      render: (r) => (
        <div>
          <div className="font-medium text-[16px] leading-6">{r.title}</div>
          <div className="karya-caption text-[var(--karya-text-secondary)]">
            {r.emp_name} ({r.emp_code}) • {formatLabel(r.category)}
          </div>
        </div>
      ),
    },
    {
      key: "weight",
      header: "Weight",
      align: "right",
      render: (r) => (
        <span className="tabular-nums font-medium">{r.weightage}%</span>
      ),
    },
    {
      key: "progress",
      header: "Achievement",
      render: (r) => (
        <div className="w-36 space-y-1">
          <div className="flex justify-between tabular-nums karya-caption">
            <span>
              {r.achieved_value} / {r.target_value}
            </span>
            <span className="font-medium">{r.progress_pct}%</span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--karya-bg-subtle)]">
            <div
              className="h-full bg-[var(--karya-brand)]"
              style={{ width: `${Math.min(100, Number(r.progress_pct))}%` }}
            />
          </div>
        </div>
      ),
    },
    {
      key: "ratings",
      header: "Self / Mgr Score",
      align: "right",
      render: (r) => (
        <span className="tabular-nums karya-caption">
          {r.self_rating ?? "—"} / {r.manager_rating ?? "—"}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={pmsTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
    {
      key: "action",
      header: "Action",
      align: "right",
      render: (r) => (
        <Button
          size="sm"
          variant="outline"
          onClick={(e) => {
            e.stopPropagation();
            setProgressGoal(r);
            setAchievedVal(r.achieved_value);
            setGoalSelfRating(r.self_rating ?? "");
            setGoalMgrRating(r.manager_rating ?? "");
          }}
        >
          Update KPI
        </Button>
      ),
    },
  ];

  const reviewColumns: DataColumn<AppraisalRow>[] = [
    {
      key: "emp",
      header: "Employee",
      sortable: true,
      sortValue: (r) => r.emp_name,
      render: (r) => (
        <div>
          <div className="font-medium">{r.emp_name}</div>
          <div className="font-mono karya-caption text-[var(--karya-text-secondary)]">
            {r.emp_code} • {r.cycle_code}
          </div>
        </div>
      ),
    },
    {
      key: "kpi_score",
      header: "Weighted KPI",
      align: "right",
      render: (r) => (
        <span className="tabular-nums font-medium">
          {r.weighted_goal_score ?? "—"}
        </span>
      ),
    },
    {
      key: "self_mgr",
      header: "Self / Mgr",
      align: "right",
      render: (r) => (
        <span className="tabular-nums">
          {r.self_rating ?? "—"} / {r.manager_rating ?? "—"}
        </span>
      ),
    },
    {
      key: "calibrated",
      header: "Final Rating & Band",
      render: (r) =>
        r.calibrated_rating ? (
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1 tabular-nums font-semibold">
              <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-500" />
              {r.calibrated_rating}/{r.rating_scale_max}
            </span>
            {r.final_band_code && (
              <StatusBadge tone={pmsTone[r.final_band_code] ?? "neutral"}>
                {formatLabel(r.final_band_code)}
              </StatusBadge>
            )}
          </div>
        ) : (
          <span className="text-[var(--karya-text-muted)]">—</span>
        ),
    },
    {
      key: "merit",
      header: "Merit / Comp Sync",
      render: (r) => (
        <div className="flex items-center gap-2 karya-caption">
          {r.promotion_recommended && (
            <StatusBadge tone="info">Promotion</StatusBadge>
          )}
          {r.increment_pct ? (
            <span className="tabular-nums font-medium">
              +{r.increment_pct}%
            </span>
          ) : null}
          {r.comp_revision_applied && (
            <StatusBadge tone="success">CTC Synced</StatusBadge>
          )}
          {!r.promotion_recommended &&
            !r.increment_pct &&
            !r.comp_revision_applied && (
              <span className="text-[var(--karya-text-muted)]">—</span>
            )}
        </div>
      ),
    },
    {
      key: "status",
      header: "Stage",
      render: (r) => (
        <StatusBadge tone={pmsTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
  ];

  const isSelectedOwnReview = Boolean(
    selectedReview &&
    me?.employee_id &&
    selectedReview.employee_id === me.employee_id,
  );

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <PageHeader
            title="Performance & OKRs"
            description="Goals, review cycles, and appraisal outcomes."
          />

          <div className="flex flex-wrap items-center gap-2">
            {(cyclesQ.data ?? []).length > 0 && (
              <select
                aria-label="Active Review Cycle"
                value={selectedCycleId}
                onChange={(e) => setSelectedCycleId(e.target.value)}
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6 font-medium"
              >
                {(cyclesQ.data ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.name} ({formatLabel(c.status)})
                  </option>
                ))}
              </select>
            )}
            {(canSelf || canManagerEdit) && selectedCycleId && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => setGoalDrawerOpen(true)}
              >
                <Target className="h-3.5 w-3.5" />
                <span>Add KPI / Goal</span>
              </Button>
            )}
            {canManageCycles && (
              <Button size="sm" onClick={() => setCycleDrawerOpen(true)}>
                <Plus className="h-3.5 w-3.5" />
                <span>New Review Cycle</span>
              </Button>
            )}
          </div>
        </div>

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            {
              id: "goals",
              label: "Goals & Weighted KPIs",
              count: goalsQ.data?.length,
            },
            {
              id: "reviews",
              label: "Appraisals & Calibration",
              count: reviewsQ.data?.length,
            },
            {
              id: "cycles",
              label: "Review Cycles",
              count: cyclesQ.data?.length ?? 0,
            },
          ]}
        />

        {/* TAB 1: GOALS & WEIGHTED KPIS */}
        {tab === "goals" && (
          <div className="space-y-4">
            {myOwnWeightTotal !== null && (
              <Card className="flex items-center justify-between px-4 py-3 text-[16px] leading-6">
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-[var(--karya-brand)]" />
                  <span>
                    My Active Goal Weightage Allocation in Selected Cycle:
                  </span>
                </div>
                <span className="tabular-nums font-semibold">
                  {myOwnWeightTotal}% / 100.00%
                </span>
              </Card>
            )}
            <DataTable
              columns={goalColumns}
              rows={goalsQ.data ?? []}
              rowKey={(r) => r.id}
              isLoading={goalsQ.isLoading}
              emptyTitle="No KPIs or goals configured for this cycle"
              emptyDescription="Set weighted goals (totaling up to 100%) aligned to individual, department, or company objectives."
            />
          </div>
        )}

        {/* TAB 2: APPRAISALS & CALIBRATION */}
        {tab === "reviews" && (
          <DataTable
            columns={reviewColumns}
            rows={reviewsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={reviewsQ.isLoading}
            onRowClick={(r) => {
              setSelectedReview(r);
              if (r.self_rating) setSelfRating(r.self_rating);
              if (r.self_achievements) setSelfAchievements(r.self_achievements);
              if (r.manager_rating) setMgrRating(r.manager_rating);
              if (r.manager_feedback) setMgrFeedback(r.manager_feedback);
              if (r.calibrated_rating) setCalRating(r.calibrated_rating);
              setCalPromo(r.promotion_recommended);
              setCalIncPct(r.increment_pct ?? "");
            }}
            emptyTitle="No appraisal reviews found"
            emptyDescription="Launch a Review Cycle with auto-enrollment to initiate self-assessments and manager evaluations."
          />
        )}

        {/* TAB 3: REVIEW CYCLES */}
        {tab === "cycles" && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(cyclesQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No performance review cycles configured yet.
              </div>
            ) : (
              (cyclesQ.data ?? []).map((c) => {
                const nextSt = NEXT_CYCLE_STATUS[c.status];
                return (
                  <div
                    key={c.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-4"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono karya-caption text-[var(--karya-text-secondary)]">
                          {c.code}
                        </span>
                        <span className="font-medium text-[16px] leading-6">
                          {c.name}
                        </span>
                        <StatusBadge tone={pmsTone[c.status] ?? "neutral"}>
                          {formatLabel(c.status)}
                        </StatusBadge>
                      </div>
                      <div className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                        {formatLabel(c.cycle_type)} • {c.period_start} →{" "}
                        {c.period_end} • Scale: 1–{c.rating_scale_max} •
                        Enrolled:{" "}
                        <span className="tabular-nums font-medium">
                          {c.enrolled_count}
                        </span>
                      </div>
                    </div>
                    {canManageCycles && nextSt && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          cycleStatusMut.mutate({ id: c.id, status: nextSt })
                        }
                      >
                        Advance to {formatLabel(nextSt)}
                      </Button>
                    )}
                  </div>
                );
              })
            )}
          </Card>
        )}
      </div>

      {/* DRAWER 1: CREATE PERFORMANCE CYCLE */}
      <Drawer
        open={cycleDrawerOpen}
        onClose={() => setCycleDrawerOpen(false)}
        title="Configure Performance Review Cycle"
        description="Auto-enrolls active and probation employees with pre-configured rating bands."
      >
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Cycle Code"
              required
              value={cycleCode}
              onChange={(e) => setCycleCode(e.target.value)}
            />
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Cadence
              </label>
              <select
                value={cycleType}
                onChange={(e) =>
                  setCycleType(
                    e.target.value as "quarterly" | "half_yearly" | "annual",
                  )
                }
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                <option value="annual">Annual</option>
                <option value="half_yearly">Half-Yearly</option>
                <option value="quarterly">Quarterly</option>
              </select>
            </div>
          </div>
          <Input
            label="Cycle Name"
            required
            value={cycleName}
            onChange={(e) => setCycleName(e.target.value)}
          />
          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Period Start"
              type="date"
              value={periodStart}
              onChange={(e) => setPeriodStart(e.target.value)}
            />
            <Input
              label="Period End"
              type="date"
              value={periodEnd}
              onChange={(e) => setPeriodEnd(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Rating Scale
            </label>
            <select
              value={ratingScale}
              onChange={(e) => setRatingScale(Number(e.target.value) as 5 | 10)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value={5}>5-Point Scale (1.00 – 5.00)</option>
              <option value={10}>10-Point Scale (1.00 – 10.00)</option>
            </select>
          </div>
          <Button
            className="w-full"
            loading={createCycleMut.isPending}
            disabled={!cycleCode || !cycleName}
            onClick={() => createCycleMut.mutate()}
          >
            Launch Review Cycle
          </Button>
        </div>
      </Drawer>

      {/* DRAWER 2: ADD WEIGHTED KPI / GOAL */}
      <Drawer
        open={goalDrawerOpen}
        onClose={() => setGoalDrawerOpen(false)}
        title="Add Weighted KPI / Objective"
        description="Active goal weightages per employee in a cycle are capped at 100.00%."
      >
        <div className="space-y-4">
          {canManagerEdit && (
            <Input
              label="Target Employee UUID (Leave blank for yourself)"
              value={goalEmpId}
              onChange={(e) => setGoalEmpId(e.target.value)}
            />
          )}
          <Input
            label="Goal / KPI Title"
            required
            value={goalTitle}
            onChange={(e) => setGoalTitle(e.target.value)}
            placeholder="e.g., Reduce monthly payroll closing turnaround to < 4 hours"
          />
          <div className="grid grid-cols-2 gap-3">
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Alignment Level
              </label>
              <select
                value={goalCategory}
                onChange={(e) =>
                  setGoalCategory(
                    e.target.value as "individual" | "department" | "company",
                  )
                }
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                <option value="individual">Individual KPI</option>
                <option value="department">Department Objective</option>
                <option value="company">Company OKR</option>
              </select>
            </div>
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Metric Unit
              </label>
              <select
                value={goalUnit}
                onChange={(e) =>
                  setGoalUnit(
                    e.target.value as "percentage" | "number" | "currency",
                  )
                }
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                <option value="percentage">Percentage (%)</option>
                <option value="number">Numeric Count</option>
                <option value="currency">Currency (₹)</option>
              </select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Target Value"
              required
              value={goalTarget}
              onChange={(e) => setGoalTarget(e.target.value)}
            />
            <Input
              label="Weightage (%)"
              required
              value={goalWeight}
              onChange={(e) => setGoalWeight(e.target.value)}
            />
          </div>
          <Input
            label="Success Criteria / Notes"
            value={goalDesc}
            onChange={(e) => setGoalDesc(e.target.value)}
          />
          <Button
            className="w-full"
            loading={createGoalMut.isPending}
            disabled={!goalTitle || !selectedCycleId}
            onClick={() => createGoalMut.mutate()}
          >
            Save Weighted Goal
          </Button>
        </div>
      </Drawer>

      {/* DRAWER 3: UPDATE GOAL PROGRESS & SCORE */}
      <Drawer
        open={Boolean(progressGoal)}
        onClose={() => setProgressGoal(null)}
        title="Update KPI Progress & Rating"
        description={
          progressGoal
            ? `${progressGoal.title} (${progressGoal.weightage}%)`
            : undefined
        }
      >
        {progressGoal && (
          <div className="space-y-4">
            <Input
              label={`Achieved Value (Target: ${progressGoal.target_value})`}
              required
              value={achievedVal}
              onChange={(e) => setAchievedVal(e.target.value)}
            />
            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Self Rating (Optional)"
                value={goalSelfRating}
                onChange={(e) => setGoalSelfRating(e.target.value)}
                placeholder="4.25"
              />
              {canManagerEdit &&
                me?.employee_id !== progressGoal.employee_id && (
                  <Input
                    label="Manager Rating (Optional)"
                    value={goalMgrRating}
                    onChange={(e) => setGoalMgrRating(e.target.value)}
                    placeholder="4.50"
                  />
                )}
            </div>
            <Button
              className="w-full"
              loading={updateProgressMut.isPending}
              onClick={() => updateProgressMut.mutate()}
            >
              Save KPI Update
            </Button>
          </div>
        )}
      </Drawer>

      {/* DRAWER 4: APPRAISAL 360 WORKBENCH */}
      <Drawer
        open={Boolean(selectedReview)}
        onClose={() => setSelectedReview(null)}
        width="lg"
        title={
          selectedReview
            ? `${selectedReview.emp_name} (${selectedReview.emp_code})`
            : "Appraisal Review"
        }
        description={
          selectedReview
            ? `${selectedReview.cycle_name} • Scale 1–${selectedReview.rating_scale_max}`
            : undefined
        }
      >
        {selectedReview && (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--karya-radius-md)] bg-[var(--karya-bg-subtle)] px-4 py-3 text-[16px] leading-6">
              <div className="flex items-center gap-2">
                <span className="text-[var(--karya-text-secondary)]">
                  Status:
                </span>
                <StatusBadge tone={pmsTone[selectedReview.status] ?? "neutral"}>
                  {formatLabel(selectedReview.status)}
                </StatusBadge>
              </div>
              <div>
                <span className="text-[var(--karya-text-secondary)]">
                  Weighted Goal Score:
                </span>{" "}
                <span className="tabular-nums font-semibold">
                  {selectedReview.weighted_goal_score ?? "—"}
                </span>
              </div>
              {(canViewComp ||
                (isSelectedOwnReview &&
                  selectedReview.status === "released")) &&
                (selectedReview.status === "calibrated" ||
                  selectedReview.status === "released") && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() =>
                      void downloadAppraisalPdf(
                        selectedReview.id,
                        selectedReview.emp_code,
                      )
                    }
                  >
                    <FileDown className="h-3.5 w-3.5" />
                    <span>Appraisal PDF</span>
                  </Button>
                )}
            </div>

            {/* A. EMPLOYEE SELF-ASSESSMENT */}
            {isSelectedOwnReview &&
              canSelf &&
              selectedReview.status !== "calibrated" &&
              selectedReview.status !== "released" && (
                <Card className="space-y-3 p-4">
                  <h3 className="text-[16px] leading-6 font-semibold">
                    Submit My Self-Assessment
                  </h3>
                  <Input
                    label={`Overall Self Rating (1.00 – ${selectedReview.rating_scale_max}.00)`}
                    required
                    value={selfRating}
                    onChange={(e) => setSelfRating(e.target.value)}
                  />
                  <div className="flex flex-col gap-2">
                    <label className="text-[16px] leading-6 font-medium">
                      Key Achievements *
                    </label>
                    <textarea
                      rows={3}
                      value={selfAchievements}
                      onChange={(e) => setSelfAchievements(e.target.value)}
                      className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] p-3 text-[16px] leading-6"
                    />
                  </div>
                  <Input
                    label="Challenges & Growth Goals"
                    value={selfChallenges}
                    onChange={(e) => setSelfChallenges(e.target.value)}
                  />
                  <Button
                    size="sm"
                    loading={selfSubmitMut.isPending}
                    disabled={selfAchievements.trim().length < 5}
                    onClick={() => selfSubmitMut.mutate()}
                  >
                    Submit Self-Assessment
                  </Button>
                </Card>
              )}

            {/* B. RELEASED APPRAISAL SUMMARY & ACKNOWLEDGEMENT FOR EMPLOYEE */}
            {isSelectedOwnReview && selectedReview.status === "released" && (
              <Card className="space-y-3 p-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-[16px] leading-6 font-semibold">
                    Final Released Appraisal
                  </h3>
                  {selectedReview.employee_acknowledged_at ? (
                    <StatusBadge tone="success">Acknowledged</StatusBadge>
                  ) : (
                    <Button
                      size="sm"
                      loading={ackMut.isPending}
                      onClick={() => ackMut.mutate(selectedReview.id)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      <span>Acknowledge Review</span>
                    </Button>
                  )}
                </div>
                <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  Calibrated Score:{" "}
                  <strong>{selectedReview.calibrated_rating}</strong> (
                  {formatLabel(selectedReview.final_band_code)})
                  {selectedReview.proposed_annual_ctc
                    ? ` • Revised Annual CTC: ₹${selectedReview.proposed_annual_ctc}`
                    : ""}
                </p>
                {selectedReview.manager_feedback && (
                  <p className="rounded bg-[var(--karya-bg-subtle)] p-3 karya-caption">
                    {selectedReview.manager_feedback}
                  </p>
                )}
              </Card>
            )}

            {/* C. REPORTING MANAGER EVALUATION */}
            {!isSelectedOwnReview &&
              (canManagerEdit || canCalibrate) &&
              selectedReview.status !== "released" && (
                <Card className="space-y-3 p-4">
                  <h3 className="text-[16px] leading-6 font-semibold">
                    1. Reporting Manager Evaluation
                  </h3>
                  {selectedReview.self_achievements && (
                    <div className="rounded bg-[var(--karya-bg-subtle)] p-3 karya-caption">
                      <div className="font-medium">
                        Employee Self-Review (
                        {selectedReview.self_rating ?? "—"}):
                      </div>
                      <p className="mt-1 text-[var(--karya-text-secondary)]">
                        {selectedReview.self_achievements}
                      </p>
                    </div>
                  )}
                  <div className="grid grid-cols-2 gap-3">
                    <Input
                      label={`Manager Rating (1–${selectedReview.rating_scale_max})`}
                      value={mgrRating}
                      onChange={(e) => setMgrRating(e.target.value)}
                    />
                    <Input
                      label="Suggested Increment % (Optional)"
                      value={mgrIncPct}
                      onChange={(e) => setMgrIncPct(e.target.value)}
                      placeholder="12.00"
                    />
                  </div>
                  <div className="flex items-center gap-4 text-[16px] leading-6">
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={mgrPromo}
                        onChange={(e) => setMgrPromo(e.target.checked)}
                      />
                      <span>Recommend Promotion</span>
                    </label>
                    {mgrPromo && (
                      <select
                        value={mgrDesigId}
                        onChange={(e) => setMgrDesigId(e.target.value)}
                        className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 karya-caption"
                      >
                        <option value="">Select New Designation</option>
                        {(desigsQ.data ?? []).map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>
                  <div className="flex flex-col gap-2">
                    <label className="text-[16px] leading-6 font-medium">
                      Manager Feedback *
                    </label>
                    <textarea
                      rows={3}
                      value={mgrFeedback}
                      onChange={(e) => setMgrFeedback(e.target.value)}
                      className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] p-3 text-[16px] leading-6"
                    />
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    loading={mgrSubmitMut.isPending}
                    disabled={mgrFeedback.trim().length < 5}
                    onClick={() => mgrSubmitMut.mutate()}
                  >
                    Submit Manager Evaluation
                  </Button>
                </Card>
              )}

            {/* D. TEAM-LEAD / PEER FEEDBACK NOTE */}
            {!isSelectedOwnReview && canFeedback && (
              <Card className="space-y-3 p-4">
                <h3 className="flex items-center gap-2 text-[16px] leading-6 font-semibold">
                  <MessageSquarePlus className="h-4 w-4 text-[var(--karya-brand)]" />
                  <span>
                    Team-Lead / Peer Feedback Notes (
                    {selectedReview.feedback_notes.length})
                  </span>
                </h3>
                {selectedReview.feedback_notes.map((n) => (
                  <div
                    key={n.id}
                    className="rounded border border-[var(--karya-border-default)] p-2.5 karya-caption"
                  >
                    <div className="font-medium">
                      {formatLabel(n.feedback_type).toUpperCase()}{" "}
                      {n.rating ? `• ${n.rating} ★` : ""}
                    </div>
                    <p className="mt-1 text-[var(--karya-text-secondary)]">
                      {n.strengths}
                    </p>
                  </div>
                ))}
                <div className="grid grid-cols-2 gap-3">
                  <div className="flex flex-col gap-2">
                    <label className="karya-caption font-medium">
                      Feedback Type
                    </label>
                    <select
                      value={fbType}
                      onChange={(e) =>
                        setFbType(
                          e.target.value as "team_lead" | "peer" | "skip_level",
                        )
                      }
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                    >
                      <option value="team_lead">Team Leader</option>
                      <option value="peer">Peer Review</option>
                      <option value="skip_level">Skip-Level</option>
                    </select>
                  </div>
                  <Input
                    label="Suggested Score"
                    value={fbRating}
                    onChange={(e) => setFbRating(e.target.value)}
                  />
                </div>
                <Input
                  label="Observed Strengths *"
                  value={fbStrengths}
                  onChange={(e) => setFbStrengths(e.target.value)}
                />
                <Input
                  label="Growth Areas"
                  value={fbImprovements}
                  onChange={(e) => setFbImprovements(e.target.value)}
                />
                <Button
                  size="sm"
                  variant="ghost"
                  loading={feedbackMut.isPending}
                  disabled={fbStrengths.trim().length < 3}
                  onClick={() => feedbackMut.mutate()}
                >
                  Add Feedback Note
                </Button>
              </Card>
            )}

            {/* E. CALIBRATION, RELEASE & COMPENSATION HANDOFF */}
            {!isSelectedOwnReview && canCalibrate && (
              <Card className="space-y-3 p-4">
                <h3 className="flex items-center gap-2 text-[16px] leading-6 font-semibold">
                  <Award className="h-4 w-4 text-[var(--karya-brand)]" />
                  <span>2. Dept / HR Calibration &amp; Merit Handoff</span>
                </h3>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <Input
                    label="Calibrated Rating"
                    value={calRating}
                    onChange={(e) => setCalRating(e.target.value)}
                  />
                  {canViewComp && (
                    <>
                      <Input
                        label="Approved Increment %"
                        value={calIncPct}
                        onChange={(e) => setCalIncPct(e.target.value)}
                        placeholder="10.00"
                      />
                      <Input
                        label="Effective Date"
                        type="date"
                        value={compEffectiveDate}
                        onChange={(e) => setCompEffectiveDate(e.target.value)}
                      />
                    </>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-4 text-[16px] leading-6">
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={calPromo}
                      onChange={(e) => setCalPromo(e.target.checked)}
                    />
                    <span>Approve Promotion</span>
                  </label>
                  {calPromo && (
                    <select
                      value={calDesigId}
                      onChange={(e) => setCalDesigId(e.target.value)}
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 karya-caption"
                    >
                      <option value="">Select Promoted Designation</option>
                      {(desigsQ.data ?? []).map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name}
                        </option>
                      ))}
                    </select>
                  )}
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={calRelease}
                      onChange={(e) => setCalRelease(e.target.checked)}
                    />
                    <span>Release Final Summary to Employee</span>
                  </label>
                </div>
                <Input
                  label="Calibration Notes"
                  value={calNotes}
                  onChange={(e) => setCalNotes(e.target.value)}
                />
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    loading={calibrateMut.isPending}
                    onClick={() => calibrateMut.mutate()}
                  >
                    Save Calibration{calRelease ? " & Release" : ""}
                  </Button>

                  {canApplyComp &&
                    (selectedReview.status === "calibrated" ||
                      selectedReview.status === "released") &&
                    !selectedReview.comp_revision_applied && (
                      <Button
                        size="sm"
                        variant="outline"
                        loading={applyCompMut.isPending}
                        onClick={() => applyCompMut.mutate()}
                      >
                        <TrendingUp className="h-3.5 w-3.5" />
                        <span>
                          Apply Effective-Dated CTC &amp; Promotion Revision
                        </span>
                      </Button>
                    )}
                </div>
              </Card>
            )}
          </div>
        )}
      </Drawer>
    </AppShell>
  );
}
