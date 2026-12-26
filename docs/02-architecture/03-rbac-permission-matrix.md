# Deliverable 4: User Roles & Permission Matrix

**Product:** KaryaHR — Multi-Tenant SaaS HRMS  
**RBAC Architecture (`D-006`, `D-007`, `D-024`):**  
- **11 Pre-Built Role Templates** (1 Platform role + 10 Tenant roles) shipped out of the box (MVP 1A).  
- **Multi-Role Tuple Evaluation (Zero Scope Leak):** Users may hold multiple roles simultaneously, evaluated strictly as `(role_permissions, role_data_scope)` pairs—access to perform `Action A` on `Target E` is granted **only if a single assigned role** permits both `A` and `E`. Every tenant employee automatically holds the `Employee` role for self-service.  
- **Custom Role Builder (MVP 1B):** Company Owners/Admins can clone templates and customize `Module × Action` + `Data Scope`, strictly bound by the **No-Privilege-Escalation Rule**.  
- **Sub-Second Revocation:** `auth_version` counter on `tenant_memberships` mirrored in Redis invalidates active JWTs in <1 second upon role revocation, suspension, or LWD deactivation.  
- **Actions Legend:** `V` = View • `C` = Create • `E` = Edit • `A` = Approve • `X` = Export • `D` = Delete (Soft-Delete / Archive) • `—` = No Access  
- **Department Head:** Department-scoped (`DEPT`) manager for the assigned department. MFA is required. Department Head can view and edit employees, attendance, leave, expenses, exits, recruitment feedback, performance, reports, and production inside that department. Department Head cannot administer the tenant: no `roles.*`, `support_access.*`, `billing.*`, or `emp.delete`.
- **Account selection:** If one email holds more than one elevated role, sign-in asks which account to use. The chosen account scopes that session. Linking an employee record keeps an existing Company Owner role.
- **Workspace role assignment:** Company Owner, Company Admin, HR Head, and HR Executive can add or remove extra workspace roles on a person. Department Head cannot assign tenant-wide workspace roles. Company Owner cannot be assigned here. HR Head and HR Executive can view and create custom roles such as Team Coach, Quality, Manager, or Developer.

---

## 1. Data-Level Scope Definitions

| Scope Code | Description |
| :--- | :--- |
| **`PLATFORM`** | Platform-level metadata & compliance packs only. **Zero default access to tenant employee/payroll data** (`D-007`). |
| **`TENANT_ALL`** | All Legal Entities, Branches, and Departments within the tenant. |
| **`SCOPED`** | Restricted to assigned Legal Entities, Branches, or Departments (configurable per user/role). |
| **`DEPT`** | Restricted to the user's assigned Department(s) and Sub-Departments. |
| **`SUB_TREE`** | All direct and indirect reportees in the reporting hierarchy beneath the manager. |
| **`DIRECT`** | Direct reportees only (used by `Team Leader` via `employees.manager_id`, requiring no separate `teams` table). |
| **`SELF`** | User's own employee record and requests only. |

---

## 2. Master Permission Matrix (All 11 Roles × All Modules)

| Module / Capability | Platform Super Admin | Company Owner | Company Admin | HR Head | HR Executive | Payroll Admin | Finance Manager | Dept Head | Reporting Manager | Team Leader | Employee |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Default Data Scope** | `PLATFORM` | `TENANT_ALL` | `TENANT_ALL` | `TENANT_ALL` | `SCOPED` | `TENANT_ALL` | `TENANT_ALL` | `DEPT` | `SUB_TREE` | `DIRECT` | `SELF` |
| **Tenant & Billing (SaaS)** | V,C,E,X *(meta)* | V,E,A,X | V,E,X | — | — | — | V,X *(invoices)* | — | — | — | — |
| **Support Access Grant** | V *(only if granted)* | V,C,E,D | V,C,E,D | — | — | — | — | — | — | — | — |
| **Statutory Rule Packs** | V,C,E,A *(global)* | V *(tenant override)* | V | V | — | V,E *(tenant opt-ins)* | V | — | — | — | — |
| **Org Structure & Policies** | — | V,C,E,D | V,C,E,D | V,C,E | V | V | V | V *(department)* | V *(directory)* | V *(directory)* | V *(directory)* |
| **Roles & Workflow Builder** | — | V,C,E,D | V,C,E,D | V,C *(roles)*; V,C,E *(workflows)* | V,C *(roles)* | — | — | — | — | — | — |
| **Employee Master (Non-Comp)** | — | V,C,E,X,D | V,C,E,X,D | V,C,E,A,X,D | V,C,E,X | V,X | V *(bank/PAN)* | V,E,X *(department)* | V *(team)* | V *(basic)* | V,E *(permitted)* |
| **Employee Compensation / CTC** | — | V,C,E,A,X | V *(if granted)* | V,C,E,X | — *(hidden)* | V,C,E,X | V,A,X | V *(if granted)* | — *(hidden)* | — *(hidden)* | V *(self)* |
| **Onboarding & Assets** | — | V,C,E,A,X | V,C,E,X | V,C,E,A,X,D | V,C,E,X | V *(bank/KYC)* | V *(assets)* | V *(department)* | V,E *(checklist)* | V *(checklist)* | V *(self)* |
| **Recruitment / ATS *(V2)*** | — | V,A,X | V,C,E,X | V,C,E,A,X,D | V,C,E,X | — | V *(budget)* | V *(feedback)* | V,E *(feedback)* | V *(feedback)* | V *(referrals)* |
| **Attendance & Shifts** | — | V,E,A,X | V,C,E,X | V,C,E,A,X | V,C,E,X | V,E *(lock)*,X | V,X | V,E,A,X *(department)* | V,E *(roster)*,A | V,A *(regularize)* | V,C *(punch/reg)* |
| **Leave Management** | — | V,E,A,X | V,C,E,X | V,C,E,A,X | V,C,E,X | V,X | V,X | V,A,X *(department)* | V,A,X | V,A *(L1)* | V,C,D *(cancel)* |
| **Payroll Processing & Lock** | — | V,A,X,E *(pre-disburse unlock)* | V *(if granted)* | V *(read-only)* | — | V,C,E,X *(maker)* | V,A,X *(checker)* | V *(if granted)* | — | — | V *(own payslip)* |
| **Statutory Returns & Tax** | — | V,X | — | V *(summary)* | — | V,C,E,X | V,A,X | — | — | — | V,C,E *(own ITD/POI)* |
| **Expense & Reimbursement** | — | V,A,X | V,C,E *(policy)* | V,X | V | V,X *(payout)* | V,E,A,X *(verify)* | V,A *(department)* | V,A | V,A *(L1)* | V,C,E *(draft)* |
| **Exit Management & F&F** | — | V,A,X | V,E,X | V,C,E,A,X | V,C,E *(clearance)* | V,C,E,X *(F&F)* | V,A,X *(F&F)* | V,A *(department)* | V,A *(L1)* | V *(handover)* | V,C *(resign)* |
| **Performance *(V2/V3)*** | — | V,A,X | V,C,E *(cycles)* | V,C,E,A,X | V | V *(increments)* | V *(budget)* | V,E,A *(department)* | V,E,A | V,E *(feedback)* | V,E *(self-review)* |
| **HR Queries & Announcements** | — | V,C,E,X | V,C,E,D | V,C,E,D | V,C,E | V,E *(payroll Q)* | V,E *(tax Q)* | V *(read)* | V *(read)* | V *(read)* | V,C *(query)* |
| **Reports & Dashboards** | V *(SaaS KPIs)* | V,X *(all)* | V,X *(all)* | V,X *(HR)* | V,X *(scoped)* | V,X *(payroll)* | V,X *(finance)* | V,X *(department)* | V,X *(team)* | V *(team)* | V *(self)* |
| **Audit Logs** | V *(platform)* | V,X *(tenant)* | V,X *(tenant)* | V *(HR events)* | — | V *(payroll)* | V *(finance)* | — | — | — | — |

---

## 3. Sensitive Field-Level Guardrails

Even if a role has `View` access to Employee Profiles, the following sensitive field groups are **masked or omitted at the API serialization layer** unless the role explicitly carries the corresponding sensitive permission flag:

| Sensitive Field Group | Permission Flag | Default Authorized Roles | Handling for Unauthorized Roles |
| :--- | :--- | :--- | :--- |
| **Salary / CTC / Variable Pay** | `emp.compensation.view` | Company Owner, HR Head, Payroll Admin, Finance Manager, Self | Omitted from JSON response & UI tabs |
| **Bank Account & IFSC** | `emp.bank.view` | Company Owner, HR Head, Payroll Admin, Finance Manager, Self | Masked (`XXXX1234`) or omitted |
| **PAN, Aadhaar, UAN, ESIC** | `emp.statutory_ids.view` | Company Owner, HR Head, HR Executive (verification), Payroll Admin, Finance Manager, Self | Aadhaar always stored/displayed masked (last 4 digits only) |
| **Payroll Runs & Bank Files** | `payroll.run.view` | Company Owner, Payroll Admin, Finance Manager | HTTP 403 Forbidden |
| **Employee KYC & Medical Docs** | `emp.documents.kyc` | Company Owner, HR Head, HR Executive (scoped), Self | Pre-signed S3 URL generation blocked (HTTP 403) |
| **Employee Tax & POI Proofs** | `emp.documents.tax_proofs` | Company Owner, Payroll Admin, Finance Manager, Self | Pre-signed S3 URL generation blocked (HTTP 403) |

---

## 4. Critical Governance Rules

1. **No-Privilege-Escalation Rule (`D-024`):** No user (including `Company Admin`) may create or edit a role to grant any permission or sensitive flag that they do not themselves already hold. Only `Company Owner` may assign Compensation, Payroll Processing, or Payroll Unlock permissions.
2. **Maker-Checker Separation & 2-Stage Payroll Lock (`D-013`, `D-023`):** `Payroll Admin` computes a run (*Maker*) and `Finance Manager` / `Company Owner` approves it (*Checker*) into **Stage 1: `Approved (Pre-Disbursement)`** (unlockable only by `Company Owner` + MFA + mandatory reason). Once bank transfer/statutory filing is confirmed, it transitions to **Stage 2: `Disbursed & Finalized`**—strictly immutable forever (all subsequent adjustments flow via Arrears or LOP Reversal in the next cycle).
3. **No Hard Deletes on Financial/Statutory Records:** The `D` (Delete) permission across Employee Master, Payroll, Statutory Returns, Leave Ledger, and Audit Logs performs **soft-deletion / archival** only.
4. **Platform Super Admin Zero-Trust Support Access (`D-007`):** Platform Super Admins cannot query any tenant's data without an active, unexpired `support_access_grants` token issued by that tenant's Company Owner/Admin. Every API request under a support token logs `impersonated_by_super_admin_id` and `support_grant_id`.
