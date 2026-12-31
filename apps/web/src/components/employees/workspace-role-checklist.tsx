"use client";

import { formatLabel } from "@/lib/format-label";

export interface AssignableRole {
  code: string;
  name: string;
  is_system_template?: boolean;
}

export const OWNER_ONLY_ROLES = new Set([
  "company_admin",
  "dept_head",
  "payroll_admin",
  "finance_manager",
]);

export function preservedAssignedRoles(
  assigned: string[] | undefined,
  actorRoleCodes: string[] | undefined,
): string[] {
  const isOwner = Boolean(actorRoleCodes?.includes("company_owner"));
  return (assigned ?? []).filter(
    (code) =>
      code === "company_owner" || (!isOwner && OWNER_ONLY_ROLES.has(code)),
  );
}

const FALLBACK_ROLES: AssignableRole[] = [
  { code: "employee", name: "Employee" },
  { code: "team_leader", name: "Team Leader" },
  { code: "reporting_manager", name: "Reporting Manager" },
  { code: "hr_executive", name: "HR Executive" },
  { code: "hr_head", name: "HR Head" },
  { code: "dept_head", name: "Department Head" },
  { code: "payroll_admin", name: "Payroll Administrator" },
  { code: "finance_manager", name: "Finance Manager" },
  { code: "company_admin", name: "Company Admin" },
];

export function assignableWorkspaceRoles(
  roles: AssignableRole[] | undefined,
  actorRoleCodes: string[] | undefined,
): AssignableRole[] {
  const source = roles && roles.length > 0 ? roles : FALLBACK_ROLES;
  const isOwner = Boolean(actorRoleCodes?.includes("company_owner"));
  return source
    .filter((role) => role.code !== "company_owner")
    .filter((role) => isOwner || !OWNER_ONLY_ROLES.has(role.code))
    .sort((a, b) => {
      if (a.code === "employee") return -1;
      if (b.code === "employee") return 1;
      return a.name.localeCompare(b.name);
    });
}

export function WorkspaceRoleChecklist({
  roles,
  selected,
  locked,
  onChange,
}: {
  roles: AssignableRole[];
  selected: string[];
  locked?: string[];
  onChange: (next: string[]) => void;
}) {
  const selectedSet = new Set(selected);
  const lockedSet = new Set(["employee", ...(locked ?? [])]);

  return (
    <fieldset className="space-y-2">
      <legend className="text-[16px] leading-6 font-medium">
        Workspace Roles
      </legend>
      <p className="karya-caption text-[var(--karya-text-muted)]">
        Employee access stays on. Add or remove extra roles such as Manager,
        Team Coach, or Quality. The person will pick an account at sign-in when
        more than one elevated role is assigned.
      </p>
      <div className="max-h-64 space-y-2 overflow-y-auto rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3">
        {roles.map((role) => {
          const checked =
            selectedSet.has(role.code) || lockedSet.has(role.code);
          const disabled = lockedSet.has(role.code);
          return (
            <label
              key={role.code}
              className="flex items-center gap-2 text-[16px] leading-6"
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={disabled}
                onChange={(event) => {
                  if (disabled) return;
                  const next = new Set(selectedSet);
                  next.add("employee");
                  if (event.target.checked) next.add(role.code);
                  else next.delete(role.code);
                  onChange(Array.from(next));
                }}
              />
              <span>
                {role.name || formatLabel(role.code)}
                {role.is_system_template === false ? " (Custom)" : ""}
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
