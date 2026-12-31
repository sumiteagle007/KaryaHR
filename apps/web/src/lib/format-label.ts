const LABELS: Record<string, string> = {
  company_owner: "Owner",
  company_admin: "Admin",
  hr_head: "HR Head",
  hr_executive: "HR Executive",
  payroll_admin: "Payroll Admin",
  reporting_manager: "Manager",
  team_leader: "Team Lead",
  dept_head: "Department Head",
  employee: "Employee",
  present: "Present",
  absent: "Absent",
  half_day: "Half Day",
  missing_punch: "Missing Punch",
  missed_punch_out: "Missed Out Punch",
  MISSED_PUNCH_OUT: "Missed Out Punch",
  holiday: "Holiday",
  wo: "Weekly Off",
  weekly_off: "Weekly Off",
  not_punched: "Not Punched",
  late: "Late",
  locked: "Locked",
  UNASSIGNED_SHIFT: "Unassigned Shift",
  unassigned_shift: "Unassigned Shift",
  OUTSIDE_WINDOW: "Outside Window",
  outside_window: "Outside Window",
  NON_PRODUCTION_DAY: "Non-Production Day",
  UNSCHEDULED_WORK_DAY: "Unscheduled Work Day",
  pending: "Pending",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Cancelled",
  canceled: "Canceled",
  draft: "Draft",
  submitted: "Submitted",
  provisional: "Provisional",
  read_only: "Read Only",
  edit: "Edit",
  full_time: "Full Time",
  part_time: "Part Time",
  contract: "Contract",
  intern: "Intern",
  active: "Active",
  inactive: "Inactive",
  onboarding: "Onboarding",
  exited: "Exited",
  notice: "Notice Period",
  cl: "Casual Leave",
  sl: "Sick Leave",
  el: "Earned Leave",
  full: "Full Day",
  first_half: "First Half",
  second_half: "Second Half",
  in: "In",
  out: "Out",
  web: "Web",
  pwa: "Mobile",
  api: "API",
  regularization: "Regularization",
  od: "On duty",
  biometric: "Biometric",
  training: "Training",
  downtime: "Downtime",
  dry_run: "Dry Run",
  disbursed: "Disbursed",
  review: "Review",
};

const SUCCESS = new Set([
  "approved",
  "present",
  "ready",
  "active",
  "completed",
  "disbursed",
  "paid",
]);
const WARNING = new Set([
  "pending",
  "provisional",
  "late",
  "half_day",
  "submitted",
  "review",
  "onboarding",
  "notice",
]);
const DANGER = new Set([
  "rejected",
  "absent",
  "cancelled",
  "canceled",
  "missing_punch",
  "missed_punch_out",
  "locked",
  "exited",
]);

export type LabelTone = "success" | "warning" | "danger" | "info" | "neutral";

export function formatLabel(value: string | null | undefined): string {
  if (!value) return "—";
  const direct = LABELS[value] ?? LABELS[value.toLowerCase()];
  if (direct) return direct;
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function labelTone(value: string | null | undefined): LabelTone {
  if (!value) return "neutral";
  const key = value.toLowerCase();
  if (SUCCESS.has(key)) return "success";
  if (WARNING.has(key)) return "warning";
  if (DANGER.has(key)) return "danger";
  if (key.includes("pending") || key.includes("provisional")) return "warning";
  if (key.includes("reject") || key.includes("absent") || key.includes("miss")) return "danger";
  if (key.includes("approv") || key.includes("present")) return "success";
  return "info";
}

export function formatRoleList(roles: string[]): string {
  return roles.map((role) => formatLabel(role)).join(" · ");
}
