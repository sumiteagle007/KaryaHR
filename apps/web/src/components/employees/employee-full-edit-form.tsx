"use client";

import * as React from "react";
import { apiFetch } from "@/lib/api-client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SearchableSelect } from "@/components/ui/searchable-select";

export const FULL_EMPLOYEE_EDIT_ROLES = ["company_owner", "hr_head", "hr_executive"] as const;

export function canFullyEditEmployeeDetails(roleCodes: string[] | undefined): boolean {
  return Boolean(roleCodes?.some((role) => (FULL_EMPLOYEE_EDIT_ROLES as readonly string[]).includes(role)));
}

interface OrgRef {
  id: string;
  name: string;
}

interface ContactDraft {
  id?: string;
  record_type: "emergency" | "dependent" | "nominee";
  name: string;
  relation: string;
  phone: string;
  nomination_pct: string;
}

export interface EmployeeFullEditValues {
  emp_code: string;
  first_name: string;
  last_name: string;
  work_email: string;
  phone: string;
  dob: string;
  gender: string;
  employment_type: string;
  employee_category: string;
  status: string;
  doj: string;
  probation_end_date: string;
  contract_end_date: string;
  legal_entity_id: string;
  branch_id: string;
  dept_id: string;
  designation_id: string;
  grade_id: string;
  manager_id: string;
  dotted_manager_id: string;
  cost_center_id: string;
  pay_group_id: string;
  shift_id: string;
  shift_effective_from: string;
  job_effective_from: string;
  job_change_reason: string;
  pan: string;
  aadhaar: string;
  uan: string;
  esic_no: string;
  bank_account: string;
  bank_ifsc: string;
  bank_name: string;
  custom_fields: Record<string, string>;
  contacts: ContactDraft[];
}

interface CustomFieldDef {
  field_key: string;
  label: string;
  field_type: string;
  options: string[];
  entity_type: string;
  is_active: boolean;
}

const selectClass =
  "h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[13px]";

export function emptyContact(): ContactDraft {
  return {
    record_type: "emergency",
    name: "",
    relation: "",
    phone: "",
    nomination_pct: "",
  };
}

export function EmployeeFullEditForm({
  token,
  tenantId,
  employeeId,
  values,
  canEditStatutory,
  canEditBank,
  saving,
  onChange,
  onCancel,
  onSubmit,
}: {
  token: string | null;
  tenantId: string | undefined;
  employeeId: string;
  values: EmployeeFullEditValues;
  canEditStatutory: boolean;
  canEditBank: boolean;
  saving: boolean;
  onChange: (next: EmployeeFullEditValues) => void;
  onCancel: () => void;
  onSubmit: () => void;
}) {
  const set = <K extends keyof EmployeeFullEditValues>(key: K, value: EmployeeFullEditValues[K]) =>
    onChange({ ...values, [key]: value });

  const [entities, setEntities] = React.useState<OrgRef[]>([]);
  const [branches, setBranches] = React.useState<OrgRef[]>([]);
  const [depts, setDepts] = React.useState<OrgRef[]>([]);
  const [designations, setDesignations] = React.useState<OrgRef[]>([]);
  const [grades, setGrades] = React.useState<OrgRef[]>([]);
  const [costCenters, setCostCenters] = React.useState<OrgRef[]>([]);
  const [payGroups, setPayGroups] = React.useState<OrgRef[]>([]);
  const [shifts, setShifts] = React.useState<OrgRef[]>([]);
  const [managers, setManagers] = React.useState<
    { id: string; emp_code: string; first_name: string; last_name: string }[]
  >([]);
  const [customFieldDefs, setCustomFieldDefs] = React.useState<CustomFieldDef[]>([]);

  React.useEffect(() => {
    if (!token) return;
    void Promise.all([
      apiFetch<OrgRef[]>("/org/legal-entities", { token }),
      apiFetch<OrgRef[]>("/org/branches", { token }),
      apiFetch<OrgRef[]>("/org/departments", { token }),
      apiFetch<OrgRef[]>("/org/designations", { token }),
      apiFetch<OrgRef[]>("/org/grades", { token }),
      apiFetch<OrgRef[]>("/org/cost-centers", { token }),
      apiFetch<OrgRef[]>("/org/pay-groups", { token }),
      apiFetch<OrgRef[]>("/attendance/shifts", { token }),
      apiFetch<{ id: string; emp_code: string; first_name: string; last_name: string }[]>(
        "/employees/picker?active_only=true",
        { token }
      ),
      apiFetch<CustomFieldDef[]>("/builders/custom-fields?entity_type=employee", { token }).catch(
        () => [] as CustomFieldDef[]
      ),
    ]).then(
      ([
        nextEntities,
        nextBranches,
        nextDepts,
        nextDesignations,
        nextGrades,
        nextCostCenters,
        nextPayGroups,
        nextShifts,
        nextManagers,
        nextCustomFields,
      ]) => {
        setEntities(nextEntities);
        setBranches(nextBranches);
        setDepts(nextDepts);
        setDesignations(nextDesignations);
        setGrades(nextGrades);
        setCostCenters(nextCostCenters);
        setPayGroups(nextPayGroups);
        setShifts(nextShifts);
        setManagers(nextManagers);
        setCustomFieldDefs(nextCustomFields.filter((field) => field.is_active));
      }
    );
  }, [token, tenantId]);

  const managerOptions = managers
    .filter((item) => item.id !== employeeId)
    .map((item) => ({
      id: item.id,
      label: `${item.emp_code} — ${item.first_name} ${item.last_name}`,
    }));

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
      className="space-y-4"
    >
      <Input label="Employee Code" required value={values.emp_code} onChange={(e) => set("emp_code", e.target.value)} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="First Name" required value={values.first_name} onChange={(e) => set("first_name", e.target.value)} />
        <Input label="Last Name" required value={values.last_name} onChange={(e) => set("last_name", e.target.value)} />
      </div>
      <Input label="Work Email" type="email" required value={values.work_email} onChange={(e) => set("work_email", e.target.value)} />
      <Input label="Phone" value={values.phone} onChange={(e) => set("phone", e.target.value)} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Date of Birth" type="date" value={values.dob} onChange={(e) => set("dob", e.target.value)} />
        <Input label="Gender" value={values.gender} onChange={(e) => set("gender", e.target.value)} />
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Employment Type
          <select className={selectClass} value={values.employment_type} onChange={(e) => set("employment_type", e.target.value)}>
            <option value="full_time">Full time</option>
            <option value="part_time">Part time</option>
            <option value="contract">Contract</option>
            <option value="intern">Intern</option>
            <option value="consultant">Consultant</option>
          </select>
        </label>
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Status
          <select className={selectClass} value={values.status} onChange={(e) => set("status", e.target.value)}>
            <option value="probation">Probation</option>
            <option value="active">Active</option>
            <option value="notice">Notice</option>
            <option value="exited">Exited</option>
          </select>
        </label>
      </div>
      <Input
        label="Employee Category"
        value={values.employee_category}
        onChange={(e) => set("employee_category", e.target.value)}
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Date of Joining" type="date" required value={values.doj} onChange={(e) => set("doj", e.target.value)} />
        <Input
          label="Probation End"
          type="date"
          value={values.probation_end_date}
          onChange={(e) => set("probation_end_date", e.target.value)}
        />
      </div>
      <Input
        label="Contract End"
        type="date"
        value={values.contract_end_date}
        onChange={(e) => set("contract_end_date", e.target.value)}
      />

      <label className="flex flex-col gap-1.5 text-[13px] font-medium">
        Legal Entity
        <select className={selectClass} value={values.legal_entity_id} onChange={(e) => set("legal_entity_id", e.target.value)}>
          {entities.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Branch
          <select className={selectClass} value={values.branch_id} onChange={(e) => set("branch_id", e.target.value)}>
            {branches.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Department
          <select className={selectClass} value={values.dept_id} onChange={(e) => set("dept_id", e.target.value)}>
            {depts.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Designation
          <select
            className={selectClass}
            value={values.designation_id}
            onChange={(e) => set("designation_id", e.target.value)}
          >
            {designations.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Grade
          <select className={selectClass} value={values.grade_id} onChange={(e) => set("grade_id", e.target.value)}>
            <option value="">None</option>
            {grades.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Cost Center
          <select
            className={selectClass}
            value={values.cost_center_id}
            onChange={(e) => set("cost_center_id", e.target.value)}
          >
            <option value="">None</option>
            {costCenters.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Pay Group
          <select className={selectClass} value={values.pay_group_id} onChange={(e) => set("pay_group_id", e.target.value)}>
            <option value="">None</option>
            {payGroups.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      </div>

      <SearchableSelect
        label="Reporting Manager"
        value={values.manager_id}
        placeholder="Search employee"
        options={managerOptions}
        onChange={(id) => set("manager_id", id)}
      />
      <SearchableSelect
        label="Dotted-line Manager"
        value={values.dotted_manager_id}
        placeholder="Search employee"
        options={managerOptions}
        onChange={(id) => set("dotted_manager_id", id)}
      />
      <label className="flex flex-col gap-1.5 text-[13px] font-medium">
        Default Shift
        <select className={selectClass} value={values.shift_id} onChange={(e) => set("shift_id", e.target.value)}>
          <option value="">Keep current / policy shift</option>
          {shifts.map((shift) => (
            <option key={shift.id} value={shift.id}>
              {shift.name}
            </option>
          ))}
        </select>
      </label>
      <Input
        label="Shift effective from"
        type="date"
        value={values.shift_effective_from}
        onChange={(e) => set("shift_effective_from", e.target.value)}
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <Input
          label="Job change effective from"
          type="date"
          value={values.job_effective_from}
          onChange={(e) => set("job_effective_from", e.target.value)}
        />
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          Job change reason
          <select
            className={selectClass}
            value={values.job_change_reason}
            onChange={(e) => set("job_change_reason", e.target.value)}
          >
            <option value="transfer">Transfer</option>
            <option value="promotion">Promotion</option>
            <option value="restructure">Restructure</option>
            <option value="pay_group_change">Pay group change</option>
          </select>
        </label>
      </div>

      {canEditStatutory && (
        <div className="space-y-3 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3">
          <p className="text-[13px] font-medium">Statutory IDs</p>
          <Input label="PAN" value={values.pan} onChange={(e) => set("pan", e.target.value)} />
          <Input
            label="Aadhaar"
            helperText="Stores only the last 4 digits."
            value={values.aadhaar}
            onChange={(e) => set("aadhaar", e.target.value)}
          />
          <Input label="UAN" value={values.uan} onChange={(e) => set("uan", e.target.value)} />
          <Input label="ESIC Number" value={values.esic_no} onChange={(e) => set("esic_no", e.target.value)} />
        </div>
      )}
      {canEditBank && (
        <div className="space-y-3 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3">
          <p className="text-[13px] font-medium">Bank Details</p>
          <Input
            label="Bank Account"
            helperText="Leave blank to keep the current account."
            value={values.bank_account}
            onChange={(e) => set("bank_account", e.target.value)}
          />
          <Input label="IFSC" value={values.bank_ifsc} onChange={(e) => set("bank_ifsc", e.target.value)} />
          <Input label="Bank Name" value={values.bank_name} onChange={(e) => set("bank_name", e.target.value)} />
        </div>
      )}

      <div className="space-y-3 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3">
        <div className="flex items-center justify-between">
          <p className="text-[13px] font-medium">Contacts & Nominees</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => set("contacts", [...values.contacts, emptyContact()])}
          >
            Add
          </Button>
        </div>
        {values.contacts.map((contact, index) => (
          <div key={contact.id ?? `new-${index}`} className="space-y-2 rounded border border-[var(--karya-border-default)] p-2">
            <label className="flex flex-col gap-1.5 text-[13px] font-medium">
              Type
              <select
                className={selectClass}
                value={contact.record_type}
                onChange={(e) => {
                  const next = [...values.contacts];
                  next[index] = { ...contact, record_type: e.target.value as ContactDraft["record_type"] };
                  set("contacts", next);
                }}
              >
                <option value="emergency">Emergency</option>
                <option value="dependent">Dependent</option>
                <option value="nominee">Nominee</option>
              </select>
            </label>
            <Input
              label="Name"
              value={contact.name}
              onChange={(e) => {
                const next = [...values.contacts];
                next[index] = { ...contact, name: e.target.value };
                set("contacts", next);
              }}
            />
            <Input
              label="Relation"
              value={contact.relation}
              onChange={(e) => {
                const next = [...values.contacts];
                next[index] = { ...contact, relation: e.target.value };
                set("contacts", next);
              }}
            />
            <Input
              label="Phone"
              value={contact.phone}
              onChange={(e) => {
                const next = [...values.contacts];
                next[index] = { ...contact, phone: e.target.value };
                set("contacts", next);
              }}
            />
            <Input
              label="Nomination %"
              value={contact.nomination_pct}
              onChange={(e) => {
                const next = [...values.contacts];
                next[index] = { ...contact, nomination_pct: e.target.value };
                set("contacts", next);
              }}
            />
            <Button
              type="button"
              variant="outline"
              onClick={() => set("contacts", values.contacts.filter((_, i) => i !== index))}
            >
              Remove
            </Button>
          </div>
        ))}
      </div>

      {customFieldDefs.length > 0 && (
        <div className="space-y-3">
          <p className="text-[13px] font-medium">Custom Fields</p>
          {customFieldDefs.map((field) =>
            field.field_type === "dropdown" ? (
              <label key={field.field_key} className="flex flex-col gap-1.5 text-[13px] font-medium">
                {field.label}
                <select
                  className={selectClass}
                  value={values.custom_fields[field.field_key] ?? ""}
                  onChange={(e) =>
                    set("custom_fields", { ...values.custom_fields, [field.field_key]: e.target.value })
                  }
                >
                  <option value="">None</option>
                  {field.options.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <Input
                key={field.field_key}
                label={field.label}
                value={values.custom_fields[field.field_key] ?? ""}
                onChange={(e) =>
                  set("custom_fields", { ...values.custom_fields, [field.field_key]: e.target.value })
                }
              />
            )
          )}
        </div>
      )}

      <div className="flex justify-end gap-2 pt-3">
        <Button variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" loading={saving}>
          Save
        </Button>
      </div>
    </form>
  );
}

export function buildFullEditPayload(values: EmployeeFullEditValues): Record<string, unknown> {
  const contacts = values.contacts
    .filter((contact) => contact.name.trim() && contact.relation.trim())
    .map((contact) => ({
      id: contact.id ?? null,
      record_type: contact.record_type,
      name: contact.name.trim(),
      relation: contact.relation.trim(),
      phone: contact.phone.trim() || null,
      nomination_pct: contact.nomination_pct.trim() ? contact.nomination_pct.trim() : null,
    }));

  const sensitive: Record<string, string | null> = {};
  if (values.pan.trim()) sensitive.pan = values.pan.trim();
  if (values.aadhaar.trim()) sensitive.aadhaar = values.aadhaar.trim();
  if (values.uan.trim()) sensitive.uan = values.uan.trim();
  if (values.esic_no.trim()) sensitive.esic_no = values.esic_no.trim();
  if (values.bank_account.trim()) sensitive.bank_account = values.bank_account.trim();
  if (values.bank_ifsc.trim()) sensitive.bank_ifsc = values.bank_ifsc.trim();
  if (values.bank_name.trim()) sensitive.bank_name = values.bank_name.trim();

  return {
    emp_code: values.emp_code,
    first_name: values.first_name,
    last_name: values.last_name,
    work_email: values.work_email,
    phone: values.phone.trim() || null,
    dob: values.dob || null,
    gender: values.gender.trim() || null,
    employment_type: values.employment_type,
    employee_category: values.employee_category.trim() || null,
    status: values.status,
    doj: values.doj,
    probation_end_date: values.probation_end_date || null,
    contract_end_date: values.contract_end_date || null,
    legal_entity_id: values.legal_entity_id,
    branch_id: values.branch_id,
    dept_id: values.dept_id,
    designation_id: values.designation_id,
    grade_id: values.grade_id || null,
    manager_id: values.manager_id || null,
    dotted_manager_id: values.dotted_manager_id || null,
    cost_center_id: values.cost_center_id || null,
    pay_group_id: values.pay_group_id || null,
    custom_fields: values.custom_fields,
    contacts,
    job_effective_from: values.job_effective_from || undefined,
    job_change_reason: values.job_change_reason,
    ...(values.shift_id
      ? { shift_id: values.shift_id, shift_effective_from: values.shift_effective_from || undefined }
      : {}),
    ...(Object.keys(sensitive).length > 0 ? { sensitive } : {}),
  };
}
