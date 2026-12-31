"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Award,
  Briefcase,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  FileDown,
  Globe,
  Plus,
  Send,
  Star,
  UserPlus,
  XCircle,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { copyToClipboard } from "@/lib/utils";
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

interface BranchOption {
  id: string;
  name: string;
}

interface DepartmentOption {
  id: string;
  name: string;
  code: string;
}

interface DesignationOption {
  id: string;
  name: string;
  code: string;
}

interface RequisitionRow {
  id: string;
  req_code: string;
  branch_id: string;
  dept_id: string;
  designation_id: string;
  title: string;
  employment_type: string;
  headcount: number;
  hired_count: number;
  budget_min_ctc: string | null;
  budget_max_ctc: string | null;
  target_hire_date: string | null;
  justification: string;
  status: string;
  approved_at: string | null;
  created_at: string;
}

interface JobPostingRow {
  id: string;
  requisition_id: string | null;
  branch_id: string;
  dept_id: string;
  designation_id: string;
  slug: string;
  title: string;
  employment_type: string;
  work_mode: string;
  experience_min_years: number;
  experience_max_years: number | null;
  description: string;
  skills: string[];
  pipeline_stages: string[];
  openings_count: number;
  is_internal_referral_open: boolean;
  status: string;
  published_at: string | null;
  created_at: string;
}

interface CandidateRow {
  id: string;
  job_posting_id: string;
  job_title: string;
  referred_by_employee_id: string | null;
  full_name: string;
  email: string;
  phone: string | null;
  source: string;
  current_company: string | null;
  total_experience_years: string;
  current_ctc: string | null;
  expected_ctc: string | null;
  notice_period_days: number | null;
  stage: string;
  rejection_reason: string | null;
  overall_score: string | null;
  notes: string | null;
  created_at: string;
}

interface InterviewRow {
  id: string;
  candidate_id: string;
  candidate_name: string;
  job_title: string;
  interviewer_membership_id: string;
  round_name: string;
  scheduled_at: string;
  duration_mins: number;
  mode: string;
  meeting_link_or_location: string | null;
  status: string;
  rating: string | null;
  competency_scores: Record<string, string>;
  recommendation: string | null;
  feedback: string | null;
  submitted_at: string | null;
}

interface JobOfferRow {
  id: string;
  offer_number: string;
  candidate_id: string;
  candidate_name: string;
  job_posting_id: string;
  job_title: string;
  pre_joiner_id: string | null;
  offered_annual_ctc: string | null;
  joining_bonus: string | null;
  proposed_doj: string;
  offer_expires_at: string;
  status: string;
  budget_warnings: string[];
  candidate_portal_token?: string | null;
  responded_at: string | null;
  decline_reason: string | null;
  created_at: string;
}

const PIPELINE_STAGES = [
  "all",
  "applied",
  "screening",
  "interview",
  "selected",
  "offered",
  "hired",
  "rejected",
] as const;

const statusTone: Record<string, BadgeTone> = {
  published: "success",
  paused: "warning",
  closed: "neutral",
  draft: "neutral",
  pending_approval: "warning",
  approved: "success",
  fulfilled: "info",
  rejected: "danger",
  applied: "neutral",
  screening: "info",
  interview: "warning",
  selected: "info",
  offered: "warning",
  hired: "success",
  scheduled: "warning",
  completed: "success",
  strong_hire: "success",
  hire: "info",
  hold: "warning",
  no_hire: "danger",
  sent: "warning",
  accepted: "success",
  declined: "danger",
  expired: "neutral",
};

export default function RecruitmentPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canViewAts = Boolean(me?.permissions.includes("recruitment.view"));
  const canCreate = Boolean(me?.permissions.includes("recruitment.create"));
  const canEdit = Boolean(me?.permissions.includes("recruitment.edit"));
  const canApproveReq = Boolean(
    me?.permissions.includes("recruitment.approve"),
  );
  const canFeedback = Boolean(
    me?.permissions.includes("recruitment.feedback") ||
    me?.permissions.includes("recruitment.edit"),
  );
  const canReferral = Boolean(
    me?.permissions.includes("recruitment.referral") ||
    me?.permissions.includes("recruitment.create"),
  );
  const canViewComp = Boolean(
    me?.sensitive_flags.includes("emp.compensation.view"),
  );

  const defaultTab = canViewAts || canReferral ? "jobs" : "interviews";
  const [tab, setTab] = React.useState<string>(defaultTab);
  const [stageFilter, setStageFilter] = React.useState<string>("all");

  // Drawers
  const [jobDrawerOpen, setJobDrawerOpen] = React.useState(false);
  const [reqDrawerOpen, setReqDrawerOpen] = React.useState(false);
  const [candidateDrawerJob, setCandidateDrawerJob] =
    React.useState<JobPostingRow | null>(null);
  const [selectedCandidate, setSelectedCandidate] =
    React.useState<CandidateRow | null>(null);
  const [scorecardInterview, setScorecardInterview] =
    React.useState<InterviewRow | null>(null);
  const [latestIssuedToken, setLatestIssuedToken] = React.useState<{
    offerNumber: string;
    token: string;
    warnings: string[];
  } | null>(null);

  // Org lookup options for drawers
  const branchesQ = useQuery({
    queryKey: ["org", "branches", me?.tenant_id],
    enabled: Boolean(token && canCreate),
    queryFn: () => apiFetch<BranchOption[]>("/org/branches", { token }),
  });
  const deptsQ = useQuery({
    queryKey: ["org", "departments", me?.tenant_id],
    enabled: Boolean(token && canCreate),
    queryFn: () => apiFetch<DepartmentOption[]>("/org/departments", { token }),
  });
  const desigsQ = useQuery({
    queryKey: ["org", "designations", me?.tenant_id],
    enabled: Boolean(token && canCreate),
    queryFn: () =>
      apiFetch<DesignationOption[]>("/org/designations", { token }),
  });

  // Recruitment queries
  const jobsQ = useQuery({
    queryKey: ["recruitment", "jobs", me?.tenant_id],
    enabled: Boolean(token && (canViewAts || canReferral)),
    queryFn: () => apiFetch<JobPostingRow[]>("/recruitment/jobs", { token }),
  });

  const candidatesQ = useQuery({
    queryKey: ["recruitment", "candidates", me?.tenant_id, stageFilter],
    enabled: Boolean(
      token &&
      canViewAts &&
      (tab === "candidates" || Boolean(selectedCandidate)),
    ),
    queryFn: () =>
      apiFetch<CandidateRow[]>(
        stageFilter === "all"
          ? "/recruitment/candidates"
          : `/recruitment/candidates?stage=${encodeURIComponent(stageFilter)}`,
        { token },
      ),
  });

  const interviewsQ = useQuery({
    queryKey: ["recruitment", "interviews", me?.tenant_id],
    enabled: Boolean(
      token && (canViewAts || canFeedback) && tab === "interviews",
    ),
    queryFn: () =>
      apiFetch<InterviewRow[]>("/recruitment/interviews", { token }),
  });

  const requisitionsQ = useQuery({
    queryKey: ["recruitment", "requisitions", me?.tenant_id],
    enabled: Boolean(
      token &&
      (canViewAts || canCreate) &&
      (tab === "requisitions" || jobDrawerOpen),
    ),
    queryFn: () =>
      apiFetch<RequisitionRow[]>("/recruitment/requisitions", { token }),
  });

  const offersQ = useQuery({
    queryKey: ["recruitment", "offers", me?.tenant_id],
    enabled: Boolean(token && canViewAts && tab === "requisitions"),
    queryFn: () => apiFetch<JobOfferRow[]>("/recruitment/offers", { token }),
  });

  // Form states — Requisition & Job Opening
  const [branchId, setBranchId] = React.useState("");
  const [deptId, setDeptId] = React.useState("");
  const [desigId, setDesigId] = React.useState("");
  const [reqTitle, setReqTitle] = React.useState("");
  const [headcount, setHeadcount] = React.useState("1");
  const [budgetMin, setBudgetMin] = React.useState("");
  const [budgetMax, setBudgetMax] = React.useState("");
  const [justification, setJustification] = React.useState("");

  const [jobReqId, setJobReqId] = React.useState("");
  const [jobTitle, setJobTitle] = React.useState("");
  const [workMode, setWorkMode] = React.useState<
    "onsite" | "hybrid" | "remote"
  >("hybrid");
  const [empType, setEmpType] = React.useState<
    "full_time" | "part_time" | "contract" | "intern" | "consultant"
  >("full_time");
  const [expMin, setExpMin] = React.useState("2");
  const [expMax, setExpMax] = React.useState("6");
  const [openingsCount, setOpeningsCount] = React.useState("1");
  const [skillsCsv, setSkillsCsv] = React.useState("Python, TypeScript, SQL");
  const [jobDesc, setJobDesc] = React.useState("");

  // Form state — Add Candidate / Referral
  const [candName, setCandName] = React.useState("");
  const [candEmail, setCandEmail] = React.useState("");
  const [candPhone, setCandPhone] = React.useState("");
  const [candCompany, setCandCompany] = React.useState("");
  const [candExp, setCandExp] = React.useState("3.0");
  const [candExpectedCtc, setCandExpectedCtc] = React.useState("");
  const [candNoticeDays, setCandNoticeDays] = React.useState("30");
  const [candNotes, setCandNotes] = React.useState("");

  // Form state — Candidate 360 actions (Stage, Interview, Offer)
  const [nextStage, setNextStage] = React.useState("screening");
  const [rejectionReason, setRejectionReason] = React.useState("");
  const [roundName, setRoundName] = React.useState("Technical Round 1");
  const [interviewerId, setInterviewerId] = React.useState("");
  const [scheduledAt, setScheduledAt] = React.useState("2026-12-22T11:00");
  const [interviewMode, setInterviewMode] = React.useState<
    "video" | "in_person" | "phone"
  >("video");
  const [meetingLink, setMeetingLink] = React.useState("");
  const [offerCtc, setOfferCtc] = React.useState("");
  const [joiningBonus, setJoiningBonus] = React.useState("0");
  const [proposedDoj, setProposedDoj] = React.useState("2027-01-15");

  // Form state — Scorecard
  const [scoreRating, setScoreRating] = React.useState("4.50");
  const [compTech, setCompTech] = React.useState("4.50");
  const [compCulture, setCompCulture] = React.useState("4.50");
  const [scoreRec, setScoreRec] = React.useState<
    "strong_hire" | "hire" | "hold" | "no_hire"
  >("hire");
  const [scoreFeedback, setScoreFeedback] = React.useState("");

  React.useEffect(() => {
    if (!branchId && branchesQ.data?.[0]) setBranchId(branchesQ.data[0].id);
    if (!deptId && deptsQ.data?.[0]) setDeptId(deptsQ.data[0].id);
    if (!desigId && desigsQ.data?.[0]) setDesigId(desigsQ.data[0].id);
  }, [branchesQ.data, deptsQ.data, desigsQ.data, branchId, deptId, desigId]);

  React.useEffect(() => {
    if (!interviewerId && me?.membership_id) {
      setInterviewerId(me.membership_id);
    }
  }, [me?.membership_id, interviewerId]);

  // Mutations
  const createReqMut = useMutation({
    mutationFn: () =>
      apiFetch<RequisitionRow>("/recruitment/requisitions", {
        method: "POST",
        token,
        body: JSON.stringify({
          branch_id: branchId,
          dept_id: deptId,
          designation_id: desigId,
          title: reqTitle,
          employment_type: empType,
          headcount: Number(headcount),
          budget_min_ctc: budgetMin || null,
          budget_max_ctc: budgetMax || null,
          justification,
        }),
      }),
    onSuccess: (created) => {
      setReqDrawerOpen(false);
      setReqTitle("");
      setJustification("");
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "requisitions"],
      });
      pushToast({
        tone: "success",
        title: `Requisition ${created.req_code} submitted to Task Inbox.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to raise requisition.",
      });
    },
  });

  const decideReqMut = useMutation({
    mutationFn: ({
      id,
      decision,
    }: {
      id: string;
      decision: "approve" | "reject";
    }) =>
      apiFetch<RequisitionRow>(`/recruitment/requisitions/${id}/decision`, {
        method: "POST",
        token,
        body: JSON.stringify({ decision }),
      }),
    onSuccess: (updated) => {
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "requisitions"],
      });
      pushToast({
        tone: updated.status === "approved" ? "success" : "warning",
        title: `Requisition ${updated.req_code} marked ${formatLabel(updated.status)}.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Decision failed.",
      });
    },
  });

  const createJobMut = useMutation({
    mutationFn: () =>
      apiFetch<JobPostingRow>("/recruitment/jobs", {
        method: "POST",
        token,
        body: JSON.stringify({
          requisition_id: jobReqId || null,
          branch_id: branchId,
          dept_id: deptId,
          designation_id: desigId,
          title: jobTitle,
          employment_type: empType,
          work_mode: workMode,
          experience_min_years: Number(expMin || 0),
          experience_max_years: expMax ? Number(expMax) : null,
          openings_count: Number(openingsCount || 1),
          skills: skillsCsv
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          description: jobDesc,
          is_internal_referral_open: true,
          publish_immediately: true,
        }),
      }),
    onSuccess: () => {
      setJobDrawerOpen(false);
      setJobTitle("");
      setJobDesc("");
      void queryClient.invalidateQueries({ queryKey: ["recruitment", "jobs"] });
      pushToast({
        tone: "success",
        title:
          "Job opening published to Careers Page & Employee Referral board.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to create job opening.",
      });
    },
  });

  const jobStatusMut = useMutation({
    mutationFn: ({
      id,
      status,
    }: {
      id: string;
      status: "published" | "paused" | "closed";
    }) =>
      apiFetch<JobPostingRow>(`/recruitment/jobs/${id}/status`, {
        method: "POST",
        token,
        body: JSON.stringify({ status }),
      }),
    onSuccess: (updated) => {
      void queryClient.invalidateQueries({ queryKey: ["recruitment", "jobs"] });
      pushToast({
        tone: "info",
        title: `${updated.title} is now ${formatLabel(updated.status)}.`,
      });
    },
  });

  const addCandidateMut = useMutation({
    mutationFn: () => {
      if (!candidateDrawerJob) throw new Error("No job selected.");
      const isReferralOnly = !canCreate;
      return apiFetch<CandidateRow>("/recruitment/candidates", {
        method: "POST",
        token,
        body: JSON.stringify({
          job_posting_id: candidateDrawerJob.id,
          full_name: candName,
          email: candEmail,
          phone: candPhone || null,
          source: isReferralOnly ? "referral" : "direct",
          current_company: candCompany || null,
          total_experience_years: candExp || "0.0",
          expected_ctc: candExpectedCtc || null,
          notice_period_days: candNoticeDays ? Number(candNoticeDays) : null,
          notes: candNotes || null,
        }),
      });
    },
    onSuccess: (created) => {
      setCandidateDrawerJob(null);
      setCandName("");
      setCandEmail("");
      setCandPhone("");
      setCandNotes("");
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "candidates"],
      });
      pushToast({
        tone: "success",
        title: `${created.full_name} added to ${created.job_title} pipeline.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Failed to submit candidate.",
      });
    },
  });

  const moveStageMut = useMutation({
    mutationFn: () => {
      if (!selectedCandidate) throw new Error("No candidate selected.");
      return apiFetch<CandidateRow>(
        `/recruitment/candidates/${selectedCandidate.id}/stage`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            target_stage: nextStage,
            rejection_reason: nextStage === "rejected" ? rejectionReason : null,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setSelectedCandidate(updated);
      setRejectionReason("");
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "candidates"],
      });
      pushToast({
        tone: "success",
        title: `${updated.full_name} moved to ${formatLabel(updated.stage)}.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Stage update failed.",
      });
    },
  });

  const scheduleInterviewMut = useMutation({
    mutationFn: () => {
      if (!selectedCandidate) throw new Error("No candidate selected.");
      return apiFetch<InterviewRow>("/recruitment/interviews", {
        method: "POST",
        token,
        body: JSON.stringify({
          candidate_id: selectedCandidate.id,
          interviewer_membership_id: interviewerId,
          round_name: roundName,
          scheduled_at: new Date(scheduledAt).toISOString(),
          duration_mins: 45,
          mode: interviewMode,
          meeting_link_or_location: meetingLink || null,
        }),
      });
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "interviews"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "candidates"],
      });
      pushToast({
        tone: "success",
        title: `Scheduled ${created.round_name} for ${created.candidate_name}.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to schedule interview.",
      });
    },
  });

  const issueOfferMut = useMutation({
    mutationFn: () => {
      if (!selectedCandidate) throw new Error("No candidate selected.");
      return apiFetch<JobOfferRow>("/recruitment/offers", {
        method: "POST",
        token,
        body: JSON.stringify({
          candidate_id: selectedCandidate.id,
          offered_annual_ctc: offerCtc,
          joining_bonus: joiningBonus || "0",
          proposed_doj: proposedDoj,
          valid_days: 7,
        }),
      });
    },
    onSuccess: (offer) => {
      setLatestIssuedToken({
        offerNumber: offer.offer_number,
        token: offer.candidate_portal_token ?? "",
        warnings: offer.budget_warnings,
      });
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "offers"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "candidates"],
      });
      pushToast({
        tone: offer.budget_warnings.length > 0 ? "warning" : "success",
        title: `Offer ${offer.offer_number} issued to ${offer.candidate_name}.`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "Failed to issue job offer.",
      });
    },
  });

  const submitScorecardMut = useMutation({
    mutationFn: () => {
      if (!scorecardInterview) throw new Error("No interview selected.");
      return apiFetch<InterviewRow>(
        `/recruitment/interviews/${scorecardInterview.id}/scorecard`,
        {
          method: "POST",
          token,
          body: JSON.stringify({
            rating: scoreRating,
            competency_scores: {
              technical: compTech,
              culture_add: compCulture,
            },
            recommendation: scoreRec,
            feedback: scoreFeedback,
          }),
        },
      );
    },
    onSuccess: (updated) => {
      setScorecardInterview(null);
      setScoreFeedback("");
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "interviews"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["recruitment", "candidates"],
      });
      pushToast({
        tone: "success",
        title: `Scorecard submitted (${updated.rating} ★ — ${updated.recommendation}).`,
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Scorecard submission failed.",
      });
    },
  });

  const downloadOfferPdf = async (offerId: string, offerNo: string) => {
    const base =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    const res = await fetch(`${base}/recruitment/offers/${offerId}/pdf`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    if (!res.ok) {
      pushToast({ tone: "danger", title: "Offer Letter PDF download failed." });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${offerNo}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const publicCareersPath = me?.tenant_slug
    ? `/api/v1/recruitment/public/careers/${me.tenant_slug}/jobs`
    : "";

  const jobColumns: DataColumn<JobPostingRow>[] = [
    {
      key: "title",
      header: "Job Opening",
      sortable: true,
      sortValue: (r) => r.title,
      render: (r) => (
        <div>
          <div className="font-medium text-[16px] leading-6">{r.title}</div>
          <div className="karya-caption text-[var(--karya-text-secondary)]">
            {formatLabel(r.employment_type)} • {formatLabel(r.work_mode)} •{" "}
            {r.experience_min_years}
            {r.experience_max_years ? `–${r.experience_max_years}` : "+"} yrs
          </div>
        </div>
      ),
    },
    {
      key: "openings",
      header: "Openings",
      align: "right",
      render: (r) => (
        <span className="tabular-nums font-medium">{r.openings_count}</span>
      ),
    },
    {
      key: "skills",
      header: "Key Skills",
      render: (r) => (
        <div className="flex flex-wrap gap-1">
          {r.skills.slice(0, 3).map((s) => (
            <span
              key={s}
              className="rounded bg-[var(--karya-bg-subtle)] px-2 py-0.5 karya-caption text-[var(--karya-text-secondary)]"
            >
              {s}
            </span>
          ))}
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={statusTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (r) => (
        <div
          className="flex items-center justify-end gap-2"
          onClick={(e) => e.stopPropagation()}
        >
          {canReferral && r.status === "published" && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setCandidateDrawerJob(r);
              }}
            >
              <UserPlus className="h-3.5 w-3.5" />
              <span>{canCreate ? "Add / Refer" : "Refer Candidate"}</span>
            </Button>
          )}
          {canEdit && r.status === "published" && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                jobStatusMut.mutate({ id: r.id, status: "paused" })
              }
            >
              Pause
            </Button>
          )}
          {canEdit && r.status !== "published" && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                jobStatusMut.mutate({ id: r.id, status: "published" })
              }
            >
              Publish
            </Button>
          )}
        </div>
      ),
    },
  ];

  const candidateColumns: DataColumn<CandidateRow>[] = [
    {
      key: "candidate",
      header: "Candidate",
      sortable: true,
      sortValue: (r) => r.full_name,
      render: (r) => (
        <div>
          <div className="font-medium">{r.full_name}</div>
          <div className="karya-caption text-[var(--karya-text-secondary)]">
            {r.email}
          </div>
        </div>
      ),
    },
    {
      key: "job",
      header: "Role",
      render: (r) => <span>{r.job_title}</span>,
    },
    {
      key: "source",
      header: "Source",
      render: (r) => (
        <StatusBadge tone={r.source === "referral" ? "info" : "neutral"}>
          {formatLabel(r.source)}
        </StatusBadge>
      ),
    },
    {
      key: "exp",
      header: "Exp / Notice",
      render: (r) => (
        <span className="tabular-nums karya-caption">
          {r.total_experience_years} yrs • {r.notice_period_days ?? "—"}d
        </span>
      ),
    },
    {
      key: "expected_ctc",
      header: "Expected CTC",
      align: "right",
      render: (r) => (
        <span className="tabular-nums karya-caption">
          {!canViewComp
            ? "Restricted"
            : r.expected_ctc
              ? `₹${r.expected_ctc}`
              : "—"}
        </span>
      ),
    },
    {
      key: "score",
      header: "Scorecard",
      align: "right",
      render: (r) =>
        r.overall_score ? (
          <span className="inline-flex items-center gap-1 tabular-nums font-semibold text-amber-700">
            <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-500" />
            {r.overall_score}
          </span>
        ) : (
          <span className="text-[var(--karya-text-muted)]">—</span>
        ),
    },
    {
      key: "stage",
      header: "Pipeline Stage",
      render: (r) => (
        <StatusBadge tone={statusTone[r.stage] ?? "neutral"}>
          {formatLabel(r.stage)}
        </StatusBadge>
      ),
    },
  ];

  const interviewColumns: DataColumn<InterviewRow>[] = [
    {
      key: "candidate",
      header: "Candidate & Role",
      render: (r) => (
        <div>
          <div className="font-medium">{r.candidate_name}</div>
          <div className="karya-caption text-[var(--karya-text-secondary)]">
            {r.job_title}
          </div>
        </div>
      ),
    },
    {
      key: "round",
      header: "Interview Round",
      render: (r) => (
        <div>
          <div className="font-medium">{r.round_name}</div>
          <div className="karya-caption text-[var(--karya-text-secondary)]">
            {formatLabel(r.mode)} • {r.duration_mins} mins
          </div>
        </div>
      ),
    },
    {
      key: "when",
      header: "Scheduled At",
      render: (r) => (
        <span className="tabular-nums karya-caption">
          {new Date(r.scheduled_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: "rating",
      header: "Rating & Verdict",
      render: (r) =>
        r.rating ? (
          <div className="flex items-center gap-2">
            <span className="tabular-nums font-semibold">{r.rating} ★</span>
            {r.recommendation && (
              <StatusBadge tone={statusTone[r.recommendation] ?? "neutral"}>
                {formatLabel(r.recommendation)}
              </StatusBadge>
            )}
          </div>
        ) : (
          <StatusBadge tone="warning">Awaiting Scorecard</StatusBadge>
        ),
    },
    {
      key: "action",
      header: "Action",
      align: "right",
      render: (r) =>
        canFeedback ? (
          <Button
            size="sm"
            variant={r.status === "completed" ? "ghost" : "outline"}
            onClick={(e) => {
              e.stopPropagation();
              setScorecardInterview(r);
              if (r.rating) setScoreRating(r.rating);
              if (r.feedback) setScoreFeedback(r.feedback);
            }}
          >
            <ClipboardCheck className="h-3.5 w-3.5" />
            <span>
              {r.status === "completed"
                ? "Update Scorecard"
                : "Submit Scorecard"}
            </span>
          </Button>
        ) : null,
    },
  ];

  const tabItems = [
    ...(canViewAts || canReferral
      ? [
          {
            id: "jobs",
            label: "Job Openings & Referrals",
            count: jobsQ.data?.length ?? 0,
          },
        ]
      : []),
    ...(canViewAts
      ? [
          {
            id: "candidates",
            label: "Candidate Pipeline (ATS)",
            count: candidatesQ.data?.length,
          },
        ]
      : []),
    ...(canViewAts || canFeedback
      ? [
          {
            id: "interviews",
            label: "Interviews & Scorecards",
            count: interviewsQ.data?.length,
          },
        ]
      : []),
    ...(canViewAts || canCreate
      ? [{ id: "requisitions", label: "Requisitions & Offers" }]
      : []),
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <PageHeader
            title="Recruitment & ATS"
            description="Requisitions, candidates, interviews, and offer handoff."
          />
          <div className="flex items-center gap-2">
            {canCreate && (
              <>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setReqDrawerOpen(true)}
                >
                  <Briefcase className="h-3.5 w-3.5" />
                  <span>Raise Requisition</span>
                </Button>
                <Button size="sm" onClick={() => setJobDrawerOpen(true)}>
                  <Plus className="h-3.5 w-3.5" />
                  <span>New Job Opening</span>
                </Button>
              </>
            )}
          </div>
        </div>

        <Tabs activeId={tab} onChange={setTab} items={tabItems} />

        {/* TAB 1: JOB OPENINGS & HOSTED CAREERS */}
        {tab === "jobs" && (
          <div className="space-y-4">
            {publicCareersPath && (
              <Card className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div className="flex items-center gap-3 text-[16px] leading-6">
                  <Globe className="h-4 w-4 text-[var(--karya-brand)]" />
                  <div>
                    <span className="font-medium">
                      Hosted Public Careers Feed:
                    </span>{" "}
                    <code className="rounded bg-[var(--karya-bg-subtle)] px-2 py-0.5 karya-caption">
                      {publicCareersPath}
                    </code>
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    void copyToClipboard(publicCareersPath);
                    pushToast({
                      tone: "info",
                      title: "Public Careers endpoint copied.",
                    });
                  }}
                >
                  <Copy className="h-3.5 w-3.5" />
                  <span>Copy Feed Path</span>
                </Button>
              </Card>
            )}

            <DataTable
              columns={jobColumns}
              rows={jobsQ.data ?? []}
              rowKey={(r) => r.id}
              isLoading={jobsQ.isLoading}
              emptyTitle="No open roles published yet"
              emptyDescription="Publish a job opening to accept external careers page applications and internal employee referrals."
            />
          </div>
        )}

        {/* TAB 2: CANDIDATE PIPELINE (ATS) */}
        {tab === "candidates" && canViewAts && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              {PIPELINE_STAGES.map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStageFilter(st)}
                  className={`rounded-full border px-3 py-1 karya-caption font-medium capitalize transition-colors ${
                    stageFilter === st
                      ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]"
                      : "border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] text-[var(--karya-text-secondary)] hover:bg-[var(--karya-bg-subtle)]"
                  }`}
                >
                  {st}
                </button>
              ))}
            </div>

            <DataTable
              columns={candidateColumns}
              rows={candidatesQ.data ?? []}
              rowKey={(r) => r.id}
              isLoading={candidatesQ.isLoading}
              onRowClick={(r) => {
                setSelectedCandidate(r);
                setNextStage(r.stage);
                setLatestIssuedToken(null);
              }}
              emptyTitle="No candidates in this stage"
              emptyDescription="Add candidates directly, invite employee referrals, or publish jobs to your Hosted Careers portal."
            />
          </div>
        )}

        {/* TAB 3: INTERVIEWS & SCORECARDS */}
        {tab === "interviews" && (
          <DataTable
            columns={interviewColumns}
            rows={interviewsQ.data ?? []}
            rowKey={(r) => r.id}
            isLoading={interviewsQ.isLoading}
            emptyTitle="No interviews scheduled"
            emptyDescription="Schedule candidate interviews from the Candidate Pipeline drawer to collect structured 1–5 ★ scorecards."
          />
        )}

        {/* TAB 4: MANPOWER REQUISITIONS & OFFERS */}
        {tab === "requisitions" && (
          <div className="space-y-6">
            <div className="space-y-2.5">
              <h2 className="text-[16px] leading-6 font-semibold">
                Manpower Requisitions
              </h2>
              <Card className="divide-y divide-[var(--karya-border-default)]">
                {(requisitionsQ.data ?? []).length === 0 ? (
                  <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                    No manpower requisitions raised yet.
                  </div>
                ) : (
                  (requisitionsQ.data ?? []).map((rq) => (
                    <div
                      key={rq.id}
                      className="flex flex-wrap items-center justify-between gap-3 px-4 py-4"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono karya-caption text-[var(--karya-text-secondary)]">
                            {rq.req_code}
                          </span>
                          <span className="font-medium text-[16px] leading-6">
                            {rq.title}
                          </span>
                          <StatusBadge
                            tone={statusTone[rq.status] ?? "neutral"}
                          >
                            {formatLabel(rq.status)}
                          </StatusBadge>
                        </div>
                        <div className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                          Headcount:{" "}
                          <span className="tabular-nums">{rq.hired_count}</span>{" "}
                          / <span className="tabular-nums">{rq.headcount}</span>{" "}
                          hired
                          {canViewComp &&
                          (rq.budget_min_ctc || rq.budget_max_ctc)
                            ? ` • Budget CTC: ₹${rq.budget_min_ctc ?? "0"} – ₹${rq.budget_max_ctc ?? "—"}`
                            : ""}
                        </div>
                      </div>

                      {canApproveReq && rq.status === "pending_approval" && (
                        <div className="flex items-center gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              decideReqMut.mutate({
                                id: rq.id,
                                decision: "reject",
                              })
                            }
                          >
                            <XCircle className="h-3.5 w-3.5" />
                            <span>Reject</span>
                          </Button>
                          <Button
                            size="sm"
                            onClick={() =>
                              decideReqMut.mutate({
                                id: rq.id,
                                decision: "approve",
                              })
                            }
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            <span>Approve</span>
                          </Button>
                        </div>
                      )}
                    </div>
                  ))
                )}
              </Card>
            </div>

            {canViewAts && (
              <div className="space-y-2.5">
                <h2 className="text-[16px] leading-6 font-semibold">
                  Job Offers &amp; Automatic Pre-Joiner Handoff
                </h2>
                <Card className="divide-y divide-[var(--karya-border-default)]">
                  {(offersQ.data ?? []).length === 0 ? (
                    <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                      No job offers issued yet. Select a candidate in the ATS
                      pipeline to generate an offer letter.
                    </div>
                  ) : (
                    (offersQ.data ?? []).map((of) => (
                      <div
                        key={of.id}
                        className="flex flex-wrap items-center justify-between gap-3 px-4 py-4"
                      >
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-mono karya-caption text-[var(--karya-text-secondary)]">
                              {of.offer_number}
                            </span>
                            <span className="font-medium text-[16px] leading-6">
                              {of.candidate_name} — {of.job_title}
                            </span>
                            <StatusBadge
                              tone={statusTone[of.status] ?? "neutral"}
                            >
                              {formatLabel(of.status)}
                            </StatusBadge>
                            {of.pre_joiner_id && (
                              <StatusBadge tone="success">
                                Pre-Joiner Provisioned
                              </StatusBadge>
                            )}
                          </div>
                          <div className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                            Proposed DOJ:{" "}
                            <span className="tabular-nums">
                              {of.proposed_doj}
                            </span>
                            {canViewComp && of.offered_annual_ctc
                              ? ` • Annual CTC: ₹${of.offered_annual_ctc}`
                              : " • Annual CTC: Restricted"}
                          </div>
                        </div>

                        {canViewComp && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              void downloadOfferPdf(of.id, of.offer_number)
                            }
                          >
                            <FileDown className="h-3.5 w-3.5" />
                            <span>Offer PDF</span>
                          </Button>
                        )}
                      </div>
                    ))
                  )}
                </Card>
              </div>
            )}
          </div>
        )}
      </div>

      {/* DRAWER 1: RAISE MANPOWER REQUISITION */}
      <Drawer
        open={reqDrawerOpen}
        onClose={() => setReqDrawerOpen(false)}
        title="Raise Manpower Requisition"
        description="Routes through the Task Inbox for budget & headcount approval."
      >
        <div className="space-y-4">
          <Input
            label="Role Title"
            required
            value={reqTitle}
            onChange={(e) => setReqTitle(e.target.value)}
            placeholder="e.g., Senior Backend Engineer"
          />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Branch
              </label>
              <select
                value={branchId}
                onChange={(e) => setBranchId(e.target.value)}
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                {(branchesQ.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Department
              </label>
              <select
                value={deptId}
                onChange={(e) => setDeptId(e.target.value)}
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                {(deptsQ.data ?? []).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Designation
              </label>
              <select
                value={desigId}
                onChange={(e) => setDesigId(e.target.value)}
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                {(desigsQ.data ?? []).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <Input
              label="Headcount"
              type="number"
              min={1}
              value={headcount}
              onChange={(e) => setHeadcount(e.target.value)}
            />
            <Input
              label="Min Annual CTC (₹)"
              value={budgetMin}
              onChange={(e) => setBudgetMin(e.target.value)}
              placeholder="1200000"
            />
            <Input
              label="Max Annual CTC (₹)"
              value={budgetMax}
              onChange={(e) => setBudgetMax(e.target.value)}
              placeholder="1800000"
            />
          </div>

          <Input
            label="Business Justification"
            required
            value={justification}
            onChange={(e) => setJustification(e.target.value)}
            placeholder="Expansion for Q1 product delivery..."
          />

          <Button
            className="w-full"
            loading={createReqMut.isPending}
            disabled={
              !reqTitle || !justification || !branchId || !deptId || !desigId
            }
            onClick={() => createReqMut.mutate()}
          >
            Submit Requisition for Approval
          </Button>
        </div>
      </Drawer>

      {/* DRAWER 2: CREATE JOB OPENING */}
      <Drawer
        open={jobDrawerOpen}
        onClose={() => setJobDrawerOpen(false)}
        title="Publish Job Opening"
        description="Publishes simultaneously to your Hosted Public Careers Page and Internal Referral board."
      >
        <div className="space-y-4">
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Linked Approved Requisition (Optional)
            </label>
            <select
              value={jobReqId}
              onChange={(e) => setJobReqId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="">— Standalone Job Opening —</option>
              {(requisitionsQ.data ?? [])
                .filter((r) => r.status === "approved")
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.req_code} — {r.title}
                  </option>
                ))}
            </select>
          </div>

          <Input
            label="Job Title"
            required
            value={jobTitle}
            onChange={(e) => setJobTitle(e.target.value)}
            placeholder="e.g., Product Designer"
          />

          <div className="grid grid-cols-2 gap-3">
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Work Mode
              </label>
              <select
                value={workMode}
                onChange={(e) =>
                  setWorkMode(e.target.value as "onsite" | "hybrid" | "remote")
                }
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                <option value="onsite">Onsite</option>
                <option value="hybrid">Hybrid</option>
                <option value="remote">Remote</option>
              </select>
            </div>
            <div className="flex flex-col gap-2">
              <label className="text-[16px] leading-6 font-medium">
                Employment Type
              </label>
              <select
                value={empType}
                onChange={(e) =>
                  setEmpType(
                    e.target.value as
                      | "full_time"
                      | "part_time"
                      | "contract"
                      | "intern"
                      | "consultant",
                  )
                }
                className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
              >
                <option value="full_time">Full Time</option>
                <option value="contract">Contract</option>
                <option value="intern">Intern</option>
                <option value="part_time">Part Time</option>
                <option value="consultant">Consultant</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <Input
              label="Min Exp (Yrs)"
              type="number"
              min={0}
              value={expMin}
              onChange={(e) => setExpMin(e.target.value)}
            />
            <Input
              label="Max Exp (Yrs)"
              type="number"
              min={0}
              value={expMax}
              onChange={(e) => setExpMax(e.target.value)}
            />
            <Input
              label="Openings"
              type="number"
              min={1}
              value={openingsCount}
              onChange={(e) => setOpeningsCount(e.target.value)}
            />
          </div>

          <Input
            label="Skills (Comma-separated)"
            value={skillsCsv}
            onChange={(e) => setSkillsCsv(e.target.value)}
          />

          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Role Description (min 15 chars) *
            </label>
            <textarea
              rows={4}
              value={jobDesc}
              onChange={(e) => setJobDesc(e.target.value)}
              placeholder="Responsibilities, must-have skills, and team impact..."
              className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] p-3 text-[16px] leading-6"
            />
          </div>

          <Button
            className="w-full"
            loading={createJobMut.isPending}
            disabled={
              !jobTitle ||
              jobDesc.trim().length < 15 ||
              !branchId ||
              !deptId ||
              !desigId
            }
            onClick={() => createJobMut.mutate()}
          >
            Publish Job Opening
          </Button>
        </div>
      </Drawer>

      {/* DRAWER 3: ADD CANDIDATE / SUBMIT EMPLOYEE REFERRAL */}
      <Drawer
        open={Boolean(candidateDrawerJob)}
        onClose={() => setCandidateDrawerJob(null)}
        title={canCreate ? "Add Candidate to Pipeline" : "Refer a Candidate"}
        description={
          candidateDrawerJob ? `Role: ${candidateDrawerJob.title}` : undefined
        }
      >
        <div className="space-y-4">
          <Input
            label="Full Name"
            required
            value={candName}
            onChange={(e) => setCandName(e.target.value)}
          />
          <Input
            label="Email Address"
            type="email"
            required
            value={candEmail}
            onChange={(e) => setCandEmail(e.target.value)}
          />
          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Phone"
              value={candPhone}
              onChange={(e) => setCandPhone(e.target.value)}
            />
            <Input
              label="Current Company"
              value={candCompany}
              onChange={(e) => setCandCompany(e.target.value)}
            />
          </div>
          <div className="grid grid-cols-3 gap-3">
            <Input
              label="Total Exp (Yrs)"
              value={candExp}
              onChange={(e) => setCandExp(e.target.value)}
            />
            <Input
              label="Notice (Days)"
              type="number"
              value={candNoticeDays}
              onChange={(e) => setCandNoticeDays(e.target.value)}
            />
            <Input
              label="Expected CTC (₹)"
              value={candExpectedCtc}
              onChange={(e) => setCandExpectedCtc(e.target.value)}
            />
          </div>
          <Input
            label="Referral / Recruiter Notes"
            value={candNotes}
            onChange={(e) => setCandNotes(e.target.value)}
          />
          <Button
            className="w-full"
            loading={addCandidateMut.isPending}
            disabled={!candName || !candEmail}
            onClick={() => addCandidateMut.mutate()}
          >
            <Send className="h-3.5 w-3.5" />
            <span>
              {canCreate ? "Add Candidate" : "Submit Employee Referral"}
            </span>
          </Button>
        </div>
      </Drawer>

      {/* DRAWER 4: CANDIDATE 360 ATS WORKBENCH (STAGE, INTERVIEW, OFFER) */}
      <Drawer
        open={Boolean(selectedCandidate)}
        onClose={() => setSelectedCandidate(null)}
        width="lg"
        title={
          selectedCandidate ? selectedCandidate.full_name : "Candidate Profile"
        }
        description={
          selectedCandidate
            ? `${selectedCandidate.job_title} • ${selectedCandidate.email}`
            : undefined
        }
      >
        {selectedCandidate && (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--karya-radius-md)] bg-[var(--karya-bg-subtle)] px-4 py-3 text-[16px] leading-6">
              <div>
                <span className="text-[var(--karya-text-secondary)]">
                  Current Stage:
                </span>{" "}
                <StatusBadge
                  tone={statusTone[selectedCandidate.stage] ?? "neutral"}
                >
                  {formatLabel(selectedCandidate.stage)}
                </StatusBadge>
              </div>
              <div>
                <span className="text-[var(--karya-text-secondary)]">
                  Overall Rating:
                </span>{" "}
                <span className="tabular-nums font-semibold">
                  {selectedCandidate.overall_score
                    ? `${selectedCandidate.overall_score} ★`
                    : "—"}
                </span>
              </div>
            </div>

            {canEdit && selectedCandidate.stage !== "hired" && (
              <Card className="space-y-3 p-4">
                <h3 className="text-[16px] leading-6 font-semibold">
                  1. Advance Pipeline Stage
                </h3>
                <div className="flex flex-wrap items-end gap-3">
                  <div className="flex flex-1 flex-col gap-2">
                    <label className="karya-caption font-medium">
                      Target Stage
                    </label>
                    <select
                      value={nextStage}
                      onChange={(e) => setNextStage(e.target.value)}
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                    >
                      {PIPELINE_STAGES.filter(
                        (s) => s !== "all" && s !== "hired",
                      ).map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </div>
                  <Button
                    size="sm"
                    loading={moveStageMut.isPending}
                    disabled={
                      nextStage === "rejected" &&
                      rejectionReason.trim().length < 3
                    }
                    onClick={() => moveStageMut.mutate()}
                  >
                    Update Stage
                  </Button>
                </div>
                {nextStage === "rejected" && (
                  <Input
                    label="Mandatory Rejection Reason"
                    required
                    value={rejectionReason}
                    onChange={(e) => setRejectionReason(e.target.value)}
                    placeholder="Skill mismatch / compensation expectations..."
                  />
                )}
              </Card>
            )}

            {canEdit && selectedCandidate.stage !== "hired" && (
              <Card className="space-y-3 p-4">
                <h3 className="flex items-center gap-2 text-[16px] leading-6 font-semibold">
                  <CalendarClock className="h-4 w-4 text-[var(--karya-brand)]" />
                  <span>2. Schedule Interview Round</span>
                </h3>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Input
                    label="Round Name"
                    value={roundName}
                    onChange={(e) => setRoundName(e.target.value)}
                  />
                  <Input
                    label="Interviewer Membership UUID"
                    value={interviewerId}
                    onChange={(e) => setInterviewerId(e.target.value)}
                  />
                  <Input
                    label="Date & Time"
                    type="datetime-local"
                    value={scheduledAt}
                    onChange={(e) => setScheduledAt(e.target.value)}
                  />
                  <div className="flex flex-col gap-2">
                    <label className="text-[16px] leading-6 font-medium">
                      Mode
                    </label>
                    <select
                      value={interviewMode}
                      onChange={(e) =>
                        setInterviewMode(
                          e.target.value as "video" | "in_person" | "phone",
                        )
                      }
                      className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                    >
                      <option value="video">Video Meet</option>
                      <option value="in_person">In Person</option>
                      <option value="phone">Phone</option>
                    </select>
                  </div>
                </div>
                <Input
                  label="Meeting Link or Room"
                  value={meetingLink}
                  onChange={(e) => setMeetingLink(e.target.value)}
                  placeholder="https://meet.google.com/..."
                />
                <Button
                  size="sm"
                  variant="outline"
                  loading={scheduleInterviewMut.isPending}
                  disabled={!roundName || !interviewerId}
                  onClick={() => scheduleInterviewMut.mutate()}
                >
                  Schedule Interview
                </Button>
              </Card>
            )}

            {canCreate &&
              canViewComp &&
              selectedCandidate.stage !== "hired" && (
                <Card className="space-y-3 p-4">
                  <h3 className="flex items-center gap-2 text-[16px] leading-6 font-semibold">
                    <Award className="h-4 w-4 text-[var(--karya-brand)]" />
                    <span>
                      3. Issue Job Offer &amp; Candidate Acceptance Link
                    </span>
                  </h3>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <Input
                      label="Annual CTC (₹)"
                      required
                      value={offerCtc}
                      onChange={(e) => setOfferCtc(e.target.value)}
                      placeholder="1500000"
                    />
                    <Input
                      label="Joining Bonus (₹)"
                      value={joiningBonus}
                      onChange={(e) => setJoiningBonus(e.target.value)}
                    />
                    <Input
                      label="Proposed DOJ"
                      type="date"
                      value={proposedDoj}
                      onChange={(e) => setProposedDoj(e.target.value)}
                    />
                  </div>
                  <Button
                    size="sm"
                    loading={issueOfferMut.isPending}
                    disabled={!offerCtc || !proposedDoj}
                    onClick={() => issueOfferMut.mutate()}
                  >
                    Generate Offer Letter &amp; Portal Token
                  </Button>

                  {latestIssuedToken && (
                    <div className="rounded-[var(--karya-radius-sm)] border border-emerald-200 bg-emerald-50/70 p-3 karya-caption text-emerald-950">
                      <div className="font-semibold">
                        Offer {latestIssuedToken.offerNumber} generated!
                      </div>
                      <p className="mt-1">
                        When the candidate accepts using their one-time token,
                        KaryaHR automatically marks them <strong>Hired</strong>{" "}
                        and creates their <strong>Pre-Joiner KYC</strong>{" "}
                        record.
                      </p>
                      {latestIssuedToken.warnings.length > 0 && (
                        <p className="mt-1 font-medium text-amber-800">
                          Budget Alert: {latestIssuedToken.warnings.join(", ")}
                        </p>
                      )}
                    </div>
                  )}
                </Card>
              )}
          </div>
        )}
      </Drawer>

      {/* DRAWER 5: STRUCTURED INTERVIEW SCORECARD */}
      <Drawer
        open={Boolean(scorecardInterview)}
        onClose={() => setScorecardInterview(null)}
        title="Interview Scorecard"
        description={
          scorecardInterview
            ? `${scorecardInterview.candidate_name} — ${scorecardInterview.round_name}`
            : undefined
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-3 gap-3">
            <Input
              label="Overall (1–5 ★)"
              required
              value={scoreRating}
              onChange={(e) => setScoreRating(e.target.value)}
            />
            <Input
              label="Technical (1–5)"
              value={compTech}
              onChange={(e) => setCompTech(e.target.value)}
            />
            <Input
              label="Culture Add (1–5)"
              value={compCulture}
              onChange={(e) => setCompCulture(e.target.value)}
            />
          </div>

          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Hiring Recommendation
            </label>
            <select
              value={scoreRec}
              onChange={(e) =>
                setScoreRec(
                  e.target.value as "strong_hire" | "hire" | "hold" | "no_hire",
                )
              }
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="strong_hire">Strong Hire</option>
              <option value="hire">Hire</option>
              <option value="hold">Hold</option>
              <option value="no_hire">No Hire</option>
            </select>
          </div>

          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Structured Feedback *
            </label>
            <textarea
              rows={4}
              value={scoreFeedback}
              onChange={(e) => setScoreFeedback(e.target.value)}
              placeholder="Strengths observed, areas of concern, and role level fit..."
              className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] p-3 text-[16px] leading-6"
            />
          </div>

          <Button
            className="w-full"
            loading={submitScorecardMut.isPending}
            disabled={scoreFeedback.trim().length < 5}
            onClick={() => submitScorecardMut.mutate()}
          >
            Submit Scorecard
          </Button>
        </div>
      </Drawer>
    </AppShell>
  );
}
