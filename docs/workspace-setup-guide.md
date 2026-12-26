# New Workspace Setup Guide

This guide lists every item a new KaryaHR workspace needs, why each item exists, and what stops working if it is skipped. It follows the product as it is built today: signup, the dashboard readiness checklist, Organization, Employees, Attendance, Leave, and Payroll.

A workspace is ready for day-to-day HR when people can be added, they can punch and apply leave, and payroll can be dry-run. Signup alone does not create that state.

## What signup already creates

A Platform owner creates a workspace at `/signup` after signing in to the Platform Console. Public visitors cannot open that form. These items are created automatically and do not need to be entered again.

| Item | What you enter | Why it exists | Significance |
| :--- | :--- | :--- | :--- |
| Company name | At least 2 characters | Names the workspace and the default legal entity | Appears on the workspace and is the starting name of the employing company |
| Workspace URL slug | Lowercase letters, numbers, hyphens | Unique address of this company | Two companies cannot share a slug. A taken slug is rejected |
| Owner name, email, password | Password at least 10 characters | Creates the first login | The owner is the only person who can sign in until more logins are provisioned |
| Plan | Starter, Growth, or Scale | Starts a 14-day trial | Seat and feature limits follow the plan |
| GSTIN | Optional | Stored on the trial subscription | Needed later for a GST invoice. Payroll itself does not require it at signup |

Signup also creates, without asking:

- A default legal entity named after the company. PAN, TAN, PF establishment code, and ESI code are left empty.
- Ten role templates: Company Owner, Company Admin, HR Head, HR Executive, Payroll Administrator, Finance Manager, Department Head, Reporting Manager, Team Leader, and Employee. Company Owner, Company Admin, HR Head, and HR Executive can later add extra roles on a person and create custom roles such as Team Coach, Quality, Manager, or Developer.
- The owner membership, with Company Owner across the whole workspace and Employee for the owner's own record.
- India as the country, and multi-entity turned off.

Signup does **not** create a branch, department, designation, pay group, shift, leave type, holiday, employee, or statutory rule pack. The dashboard checklist marks "Legal Entity, Workspace & Default RBAC Templates Provisioned" complete as soon as signup finishes. The other three checklist steps stay open.

## Order of setup

Do these in order. Later steps depend on earlier ones.

1. Secure the owner login with MFA.
2. Record the legal entity's statutory identifiers.
3. Create at least one branch, including the office coordinates.
4. Create departments and designations.
5. Create at least one pay group.
6. Create shifts, an attendance policy, and the holiday calendar.
7. Create leave types.
8. Add employees, with compensation and, where needed, a login.
9. Seed India statutory rules and run a payroll dry run.

Company Owner and Company Admin can add and delete organization records. HR Head can add records and set a branch location, and cannot delete. Company Owner, Company Admin, Payroll Administrator, and Finance Manager must enroll MFA before they can use the workspace. HR Head does not require MFA.

## 1. Owner MFA

**Required.** After the first owner login, KaryaHR asks the owner to enroll an authenticator app.

**Why.** The owner can see every employee, change organization records, and approve payroll. A password alone is not enough for that access.

**If skipped.** The owner cannot finish signing in. Privileged work stays blocked until MFA is enrolled.

## 2. Legal entity

**Created at signup. Statutory identifiers still need to be filled.**

The default legal entity is the employing company. Branches, departments, pay groups, and payroll runs all hang off it.

| Field | Required to add employees? | Why it matters |
| :--- | :--- | :--- |
| Name | Yes, already set | Identifies the employer |
| PAN | No for adding people. Yes before statutory filings | Income-tax identity of the company |
| TAN | No for adding people. Yes before TDS returns | Tax deduction account used for Form 24Q and Form 16 |
| PF establishment code | No for adding people. Yes before PF filings | Identifies the company to EPFO |
| ESI code | No for adding people. Yes before ESI filings | Identifies the company for ESI |

**Significance.** Employees can be added while these codes are empty. Payslips and statutory exports are not filing-ready until the codes are recorded. The Organization screen does not currently show or edit these fields. They can be supplied when a legal entity is created through the API (`POST /api/v1/org/legal-entities`). There is no screen to update the default entity after signup.

A second legal entity is only needed when the company employs people under more than one registered entity. Leave multi-entity off until that is true.

## 3. Branch, including office location

**Required before any employee can be added.** Open Organization, Branches, Add Branch.

| Field | Rule | Why it is required | Significance |
| :--- | :--- | :--- | :--- |
| Name | At least 2 characters | The work location employees are assigned to | Every employee must belong to a branch |
| State code | Required, for example `KA` or `MH` | Professional Tax and Labour Welfare Fund are state rules | The wrong state produces the wrong statutory deduction |
| Latitude and longitude | Required. Latitude −90 to 90, longitude −180 to 180 | The office point used for punch in and punch out | Without a saved point, the 100 metre punch rule cannot run |
| Punch radius | Defaults to 100 metres. Allowed range 10 to 50,000 | Distance from the office point inside which an office punch is accepted | A punch farther than this radius is rejected with `OUTSIDE_GEOFENCE`. A missing phone location is rejected with `GPS_REQUIRED` |
| Timezone | Defaults to Asia/Kolkata | Attendance dates follow the branch clock | Keeps punch times aligned to the office day |
| Allowed office IPs | Optional | Restricts web clock-in to office Wi-Fi | Leave empty unless web punches must be limited to known office networks |

**Use current location** fills latitude and longitude from the browser, if the browser is allowed to share location. Otherwise type the coordinates. Example: `12.971599`, `77.594566`.

**Significance of the location.** Office punches are accepted only inside the radius, unless the punch is marked work from home. Biometric punches skip the geofence. A branch saved earlier without coordinates shows **Location not set**. Use **Set location** before relying on the punch rule. Work-from-home punches are not checked against the office radius.

An admin can delete a branch only when no employee is assigned to it. A branch that still has employees returns `BRANCH_IN_USE`.

## 4. Departments

**Required before any employee can be added.** Organization, Departments.

Each department needs a name and a short code, for example Engineering and `ENG`. A parent department is optional.

**Why.** Every employee must be placed in a department. Department Head has company-wide admin access, and cannot add employees. Leave and attendance reporting also group people this way.

**If skipped.** The employee form and the Excel import reject the row, because the department name will not match a department in this workspace.

A department can be deleted only when it has no employees and no child departments.

## 5. Designations

**Required before any employee can be added.** Organization, Designations.

Each designation needs a name and a code, for example Software Engineer and `SE`.

**Why.** The designation is the job title on the employee record, the directory, and letters. Payroll and approvals do not calculate from the title, but the employee cannot be saved without one.

**If skipped.** Employee create and Excel import fail for the same reason as a missing department.

A designation can be deleted only when no employee holds it.

## 6. Pay group

**Required before payroll can run.** Organization, Pay Groups.

| Field | Default | Why it matters |
| :--- | :--- | :--- |
| Name | Required | The payroll calendar employees are paid on, for example Monthly Staff |
| Pay day | 1 | The day salary is due |
| Attendance cutoff start and end | 1 and 31 | The attendance window included in that month's pay |
| Day calculation basis | Calendar days | How a month is counted for loss of pay: calendar days, fixed 30, or working days |

**Significance.** A payroll run is always for one pay group, one year, and one month. Employees with no pay group are still included in a run for that group. Employees assigned to a different pay group are left out. Create the pay group before the first dry run, and assign people to it when their cutoff differs from the default group.

A pay group can be deleted only when no employee and no payroll run still use it.

## 7. Shifts

**Required for the dashboard checklist. Needed before attendance can judge late, half day, and overtime.**

A shift records:

- Name, start time, and end time
- Whether it is a night shift
- Grace minutes, default 15
- Minimum minutes for a full day, default 480, and for a half day, default 240
- Overtime eligibility, threshold, and multiplier

**Why.** Punch times are only raw events until a shift says when the day starts, how much grace is allowed, and how many minutes count as a full day.

**If skipped.** The checklist item "Branches, Departments, Shifts & Leave Policies Configured" stays incomplete, because it requires at least one branch, one shift, and one leave type. The current Attendance screen can punch and regularize. It does not have a form to create a shift. Shifts are created with `POST /api/v1/attendance/shifts`.

## 8. Attendance policy

**Needed for weekly offs, punch pairing, and regularization limits.**

A policy can apply to the company, a branch, a department, or one employee. It records the shift, whether punches are paired first-to-last or as paired hours, weekly off days (Sunday by default), late-penalty rules, overtime rules, and the monthly regularization cap (default 3).

**Why.** Two offices can share a shift and still differ on weekly off or how many missed punches a person may correct in a month.

**If skipped.** Attendance has no company rule for weekly off or regularization limits. The Attendance screen does not create policies. Use `POST /api/v1/attendance/policies`.

## 9. Holiday calendar

**Needed so a holiday is not treated as an absence.**

Each holiday needs a date and a name. It can apply to one branch, or to every branch when no branch is set. Mark a holiday optional when employees may choose to work.

**Why.** Leave day counts, sandwich rules, and loss of pay all depend on which dates are holidays for that branch. A Karnataka office and a Maharashtra office often do not share the same holiday list.

**If skipped.** Those dates are ordinary working days. An HR Head adds them from Holiday List, either one date at a time or by uploading the Excel or CSV template.

## 10. Leave types

**Required for the dashboard checklist and for anyone to apply leave.**

The India starter set is:

| Code | Name | Annual entitlement | Notes |
| :--- | :--- | :--- | :--- |
| CL | Casual Leave | 12 days | Paid. Accrues monthly |
| SL | Sick Leave | 6 days | Paid. Attachment expected after 2 days |
| EL | Earned / Privilege Leave | 15 days | Paid. Sandwich rule on. Carry forward up to 30. Encashable. Not for employees still on probation |
| COFF | Compensatory Off | 0 | Credited when earned. Expires in 60 days |
| ML | Maternity Leave | 182 days | Female employees, minimum tenure 80 days |
| PL | Paternity Leave | 5 days | Male employees |
| LWP | Leave Without Pay | 0 | Unpaid. Sandwich rule on |

**Why.** A leave request must name a leave type. Balances, accrual, carry forward, and unpaid leave that reduces salary all come from the type.

**If skipped.** The Leave screen has no type to apply against, and the readiness checklist stays incomplete. The Leave screen does not create types. Seed the India set with `POST /api/v1/leave/types/seed-india-defaults`, or create a custom type with `POST /api/v1/leave/types`.

## 11. Employees

**Required.** Dashboard checklist "Employees Onboarded" completes only when the workspace has more than one employee. Open Employees, or import the Excel template.

Each employee needs:

| Field | Why it is required | Significance |
| :--- | :--- | :--- |
| First name, last name, work email | Identity of the person | Email is how a login is later matched |
| Date of joining | Start of employment | Probation, leave eligibility, and payroll proration start here |
| Branch | Work location | State for Professional Tax, and the office point for punch |
| Department | Place in the organization | Scopes department-head visibility |
| Designation | Job title | Required on the employee record |
| Annual CTC | Pay basis | Payroll skips an employee who has no compensation record (`SKIPPED_NO_COMPENSATION`) |

Optional, and important before the first live payroll:

- Manager, so leave and attendance approvals have someone to go to
- Pay group, when the person is not on the default payroll calendar
- PAN, UAN, ESI number, bank account, and IFSC, so statutory deductions and salary payment have the identifiers they need
- A login, with an initial password of at least 8 characters and a role. Without a login the person is in the directory and cannot punch, apply leave, or open a payslip

The Excel template columns are employee code, first name, last name, work email, date of joining, employment type, branch name, department name, designation name, annual CTC, PAN, bank account, and IFSC. Branch, department, and designation must already exist, and the names must match exactly.

**Significance.** The employee record is what attendance, leave, and payroll attach to. Adding the owner as an employee is useful if the owner will punch or appear on payroll. The owner login by itself is not an employee record.

## 12. Roles for the people who will run the workspace

Signup creates the ten role templates. It does not assign them to anyone except the owner.

| Role | Give it to | Why |
| :--- | :--- | :--- |
| Company Admin | A second administrator | Can add and delete organization records. Must use MFA |
| HR Head | The person who maintains people and policies | Can add branches, departments, designations, and pay groups, and set office location. Cannot delete those records |
| HR Executive | HR staff limited to a scope | Day-to-day employee work inside the assigned scope |
| Payroll Administrator | The person who runs payroll | Computes and locks payroll. Must use MFA |
| Finance Manager | The person who reviews pay | Finance view of payroll. Must use MFA |
| Reporting Manager | People managers | Sees and approves for their reporting line |

**Significance.** Leaving every operational task with the owner concentrates payroll, employee data, and organization changes in one login. Assign the roles before inviting the rest of the company.

## 13. Statutory rules and the first payroll dry run

**Required before payroll figures can be trusted.** Open Payroll.

1. Seed the India statutory rule packs. This loads baseline EPF, ESI, Professional Tax, LWF, and TDS rules.
2. Select the pay group, year, and month.
3. Run a dry run. A dry run calculates pay without treating the month as final.
4. Review employees who were skipped for missing compensation, and review Professional Tax against each branch state.

**Why.** Statutory rates are effective-dated rule packs, not fixed numbers in the employee record. The dry run is the check that pay groups, compensation, attendance, and those rules produce a payable result.

**If skipped.** The checklist item "Run First Sandbox Dry-Run or Live Monthly Payroll" stays incomplete. A live run should not be the first calculation.

If an employee has no salary structure, payroll uses the default India component split of annual CTC. A custom salary structure is optional on day one. Add one when Basic, HRA, and other components must follow the company's own formulas. The Payroll screen does not create salary structures. Use `POST /api/v1/payroll/structures`.

## Optional on day one

These are real setup items. A small company can start without them.

| Item | Turn it on when | Significance |
| :--- | :--- | :--- |
| Grades or bands | Leave or expense limits differ by level | Adds a grade on the designation and the employee |
| Cost centers | Payroll journals must split by project or department | Groups payroll cost. Does not change net pay by itself |
| Dotted-line manager | Someone reports to a project manager as well as a line manager | Records the second reporting line |
| Employee categories | Office, field, and shift staff follow different rules | Classifies people for later policy differences |
| Employee ID series | Employee codes should be generated, for example `EMP` plus a number | If no series exists, enter the employee code or let the import supply it |
| Extra legal entity | A second registered employer exists | Each entity can carry its own PAN, TAN, PF, and ESI codes |
| Approval workflows | Leave or attendance should follow a custom approval path | Settings can create a workflow. The default path still needs a manager on the employee |
| Custom fields | The directory needs a field KaryaHR does not already store | Adds the field without changing payroll |

## What the dashboard checklist actually checks

The Workspace Readiness Checklist on the dashboard is a short status, not the full setup list.

| Checklist step | Marked complete when | Still required even after it turns green |
| :--- | :--- | :--- |
| Legal entity, workspace, and roles | Always, after signup | Owner MFA. Legal-entity PAN, TAN, PF, and ESI before filings |
| Branches, departments, shifts, and leave policies | At least one branch, one shift, and one leave type | Departments and designations, which employees cannot be saved without. Office coordinates on each branch. Attendance policy and holidays |
| Employees onboarded | More than one employee | Compensation, and a login for anyone who must punch or apply leave |
| First payroll | Any payroll run exists, including a dry run | A pay group, seeded statutory rules, and a review of the dry-run result |

The checklist links for the first two steps both open Organization. Shifts and leave types are not created on that screen.

## Screens that can finish setup today

| Setup item | Where to do it now |
| :--- | :--- |
| Workspace, owner, plan | `/signup` |
| Owner MFA | First owner sign-in |
| Branch, coordinates, 100 metre radius | Organization, Branches |
| Department, designation, pay group | Organization |
| Optional grades, cost centers, dotted manager, categories | Organization, Optional Toggles. Creating the grade or cost center records themselves is API-only |
| Employee, CTC, login | Employees, or Excel import |
| Statutory rule packs and payroll dry run | Payroll |
| Roles already exist as templates | Assign a role when provisioning the employee login |
| Legal-entity PAN, TAN, PF, ESI | API. Not on the Organization screen |
| Shift and attendance policy | API. Not on the Attendance screen |
| Holiday list | Holiday List. Add one date, or upload the Excel or CSV template |
| Leave types | API. Not on the Leave screen |
| Salary structure | API. Not on the Payroll screen |
| Employee ID series | API. Not on the Organization screen |

## Minimum set for a new workspace

Before inviting employees, the workspace needs all of the following:

1. Owner MFA enrolled.
2. One branch with state, latitude, longitude, and the punch radius.
3. At least one department and one designation.
4. One pay group.
5. One shift and the India leave types.
6. Holiday calendar for the branch state.
7. Each employee saved with branch, department, designation, joining date, and CTC.
8. A login for each person who will punch or apply leave.
9. India statutory rules seeded, and one payroll dry run reviewed.

Until the branch coordinates are saved, office punch in and punch out are not limited to 100 metres. Until leave types exist, employees cannot apply leave. Until a pay group and compensation exist, payroll cannot produce a usable dry run.
