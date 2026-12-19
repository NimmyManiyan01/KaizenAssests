# WareHub HSE implementation tracker

## Phase 1

- Safety Engineer workspace and Head Admin read-only monitoring.
- Six database-driven, versioned Work Permit templates with common form fields, permit-specific field themes, dynamic checklist answers, N/A justification, requester declaration/sign-off, protected attachments, printing, and status history.
- Lifecycle validation now covers Draft, Submitted, Under Review, Approved, Authorized Issue, Active, Completion Review, Closed, Returned for Correction, Rejected, Suspended, Expired, and Cancelled. Expiry is derived from the stored end time; no fixed nine-hour rule is used.
- Approval requires an explicit `hse:permit:approve` permission and a different user from the requester. Issue requires `hse:permit:issue`; operational issue is intentionally disabled until client approvers and approved templates are confirmed. Provisional templates remain DEMO ONLY and cannot authorize hazardous work.
- Additive migration: `hse_phase1_work_permit_enhancement_20261217` adds permit metadata/history and nullable common-form columns. No WMS workflow dependency was introduced.

## Phase 2

| Module | Implemented |
| --- | --- |
| Plant Observations | Unsafe act and condition reporting, severity, ownership, evidence, due dates, verification, closure and reopening |
| Equipment Master | Equipment register, original equipment QR lookup and reprinting, documents and inspection history |
| Third-Party Inspections | Equipment-linked inspection records, certificates, renewal history, dynamic validity and attention alerts |
| Incidents & Accidents | Restricted injury and personal details, protected files, investigation, corrective action and closure |
| Near Miss Reporting | Separate reporting and counts with the shared investigation workflow |
| HSE Training | Employee and contractor attendance without login accounts, assessments and certificates |
| Toolbox Talks | Attendance, discussion, photos and daily, weekly and monthly filtering |
| Safe Working Man-hours | Unique daily area records, actual regular plus overtime hours, and date-range totals |
| SOP Management | PDF preview and download, version history, publication and superseding of earlier versions |
| Dashboard and Reports | Persisted KPIs, monthly trends, attention list, general and module reports, filters and CSV export |

The original register tables were added by `hse_phase2_records`. The archive at `backend/business-service/backups/ams_business-before-hse-phase2-20261215-150103.dump` was checked with `pg_restore --list`. The current Phase 2 enhancement reuses those tables, the audit log, and the notification table. Local Alembic reported `hse_phase1_work_permit_enhancement_20261217` as head. This enhancement requires no migration or database backup.

### Phase 2 register enhancement

- Plant Observations, Incidents & Accidents, and Near Miss Reporting already supported basic CRUD, register filters, status changes, and attachments. They now record assignment and corrective-action history, compute overdue counts from the target date, and require corrective evidence and recorded verification before closure. Safety Engineers can return evidence for correction or reopen closed records with a reason. Legacy workflow labels are accepted and displayed as the corresponding current states.
- Safety Engineers can bind corrective work to an existing active staff username. Assigned staff can use `/hse?tab=assigned` to view only their action references and explicitly shared instructions, then submit evidence for verification. Their access does not extend to general register details, reports, or protected files.
- The existing Equipment Master retains its tracking IDs, HSE QR lookup, and inspection history when equipment is deactivated. Equipment details show the latest completed certification per inspection type. Inspection records show their linked equipment, certificate dates, result, and supporting files. New passed inspections require certificate evidence. An older certificate and its record remain accessible after renewal.
- The scheduler checks expiry on an hourly interval. `HSE_INSPECTION_REMINDER_DAYS` defaults to `30,15,7,1,0`. The job writes role-scoped, deduplicated in-app reminders for Safety Engineers and Head Admin and displays them in the HSE dashboard. PostgreSQL serializes concurrent reminder runs. `HSE_INCIDENT_CLASSIFICATIONS` configures display and entry labels without rewriting historical counts.
- Work Permit details resolve exact HSE equipment tracking IDs entered as a comma- or newline-separated list in Associated equipment. Certification information is informational and does not enter the Work Permit authorization rules.

Changed files:

- Backend HSE and scheduler: `app/modules/hse/phase2.py`, `registers.py`, `reminders.py`, `router.py`, and `app/main.py`.
- Backend integration boundaries: `app/security/site_operations.py` permits only the assigned-action endpoints in site staff sessions. `app/modules/notification/infrastructure/api/router.py` keeps HSE reminders out of the general feed and reserves the reminder type for the scheduler.
- Frontend: `src/components/hse/hse-register.tsx`, `hse-analytics.tsx`, `hse-workspace.tsx`, `hse-assigned-actions.tsx`, `src/lib/hse.ts`, `src/lib/api-client.ts`, and `src/routes/hse.tsx`.
- Verification: `backend/business-service/tests/test_hse_registers.py`, `frontend/tests/e2e/hse-phase2-local.spec.ts`, and this tracker. Existing Phase 1 worktree changes predate this enhancement.

Verification:

- Native PostgreSQL rollback-only API tests exercised all five modules, including assignment ownership, evidence and file access restrictions, verification, reopening, renewal history, and Work Permit certification lookup. The production bearer resolver authenticated isolated Safety Engineer, Head Admin, and assigned staff sessions against the same transaction. In the final seven-test register run, APScheduler dispatched the registered hourly job on demand. A second invocation left one notification per intended role for the same reminder.
- The combined backend run passed 69 tests. It included the Work Permit lifecycle suite and WMS regressions for ASN status, Site hierarchy, preassembly receipt QC, and Material Packages. Frontend Vitest passed 24 tests. The local Chrome smoke test passed for all five register forms and the assignee screen with a fixture session and mocked API responses.
- Browser verification with existing staff credentials remains open. Reminders are in-app only. Email delivery is unverified. Existing legacy assignments recorded as names or departments require an explicit staff username before the assignee can submit evidence. Certification is reported per recorded inspection type. A client-approved equipment-to-required-inspection-type matrix has not been supplied. A separate TypeScript check still reports existing nullable Work Permit inputs and duplicate declarations in the shared API client.

Manual Phase 2 validation:

1. Sign in as a Safety Engineer. Create an observation and a near miss, set target dates, and assign an active staff username with shareable instructions. Open the assigned screen as that staff member, upload evidence, and verify closure and reopening history as the Safety Engineer.
2. Register equipment, add a passed inspection and certificate, and record a renewal as a new inspection. Confirm the history retains both files and the current status follows the latest completed inspection. Deactivate and reactivate the equipment and confirm its tracking ID and QR stay the same.
3. Use an isolated inspection that expires at a configured interval and verify the reminder appears in the HSE dashboard. Compare with a second scheduler run on the same date. Use an equipment tracking ID in an existing test permit and check its certification summary.
4. Check the incident investigation and verification workflow. Confirm Head Admin details and exports omit sensitive data, the file request is denied, and near-miss counts stay separate.

## Pending client decisions

- Confirm production inspection reminder thresholds, recipients, and required inspection types. The current proposed intervals and HSE roles are the defaults.
- Confirm which incidents reset the incident-free clock, the scope of that clock, and any exclusions. The provisional facility-wide setting `HSE_INCIDENT_FREE_FROM` accepts an ISO date in the backend environment and sums recorded person-hours on and after that date. Without a configured date, the dashboard reports incident-free hours as unavailable.
- Confirm the participant identifiers needed to report unique people trained across sessions. The dashboard reports employee training attendances recorded on completed sessions.
- Supply approved SOP documents, final permit checklists, and the approval and retention policies for real work.
- Confirm independent permit approver/issuer accounts and grant model (`hse:permit:approve`, `hse:permit:issue`). Until confirmed, operational issue remains disabled.
- Approve the six checklist versions and permit-specific field definitions; replace DEMO ONLY templates before real hazardous work.
- Confirm the master-data source/selection rules for plant, area, zone, equipment, contractor, project/unit, and the document/photo retention policy.

Safety Engineers manage HSE records. Head Admin can monitor HSE read-only, with sensitive incident text and files withheld. WMS transactions, roles, inventory and permit dependencies have no HSE Phase 2 changes.

## Verification

- Native PostgreSQL 19 service was running on `127.0.0.1:5432`; connection verified to `ams_business` as `ams_business`. Initial Alembic revision: `hse_phase2_records`.
- Fresh verified custom-format backup created before migration: `backend/business-service/backups/ams_business-before-hse-phase1-enhancement-20261217.dump` (TOC inspected using `pg_restore --list`).
- Applied `hse_phase1_work_permit_enhancement_20261217`; resulting Alembic head confirmed. Migration contains additive columns and history table only; no user/business rows were intentionally changed.
- Existing environment reused at `backend/.venv` (Python 3.13; SQLAlchemy 2.0.36, Alembic 1.14.0, pytest 8.3.4, asyncpg 0.30.0). Backend `/health` and frontend `/` returned HTTP 200 on ports 8000 and 5173.
- HSE tests: `tests/test_hse_permits.py tests/test_hse_registers.py` → 7 passed, 1 skipped. The register integration test remains opt-in/rollback-only and skipped in this run.
- WMS regression tests: ASN status, Site hierarchy scoping, preassembly receipt QC, and Material Packages → 39 passed, 1 skipped.
- Frontend Vitest suite → 23 passed across 6 files.
- Authenticated local API smoke test verified six version-1 DEMO ONLY templates, dynamic checklist retrieval, persisted draft, missing mandatory checklist blocks submission, submitted status history, approval-scope enforcement, Head Admin transition denial, and issue remains disabled. The smoke test cleaned up only its unique fixture permit.

### Phase 1 lifecycle follow-up

- The earlier smoke fixture switched to the reviewer before submitting a creator-owned draft, which correctly caused a conflict under the old handler. It also expected approval to fail after a valid review. The underlying UI/API defect was that the menu used state-based actions while the write endpoint applied separate permission checks. The old close action also skipped Completion Review, and the transition response omitted recorded history.
- The API now uses one state map and the same authorization gate for the menu and transition requests. The creator submits and corrects their own permit. An independent Safety Engineer with explicit approval permission can review and approve. Existing `Pending Approval` records retain their status, filter, badge, and approval path. Active or Suspended records must go through Completion Review before closure.
- DEMO ONLY permits cannot be issued, activated, or resumed, including when a fixture identity has issue permission. The catalog and work register share the expanded status list, and the details dialog displays the transition history and checklist answer returned by the API.
- Backend verification passed 23 tests, including the opt-in rollback-only PostgreSQL HSE register check. The isolated SQLite API fixture checked 672 status/action/identity combinations, independent approval, self-approval rejection, expiry, and the progression from a seeded legacy Active record through suspension and closure. Frontend Vitest passed 24 tests across seven files, including the legacy status filter and closure action payload.
- Approval grants were exercised through test identities. The current staff session path does not provision those grants, and a real Safety Engineer browser session with approval authority remains unverified. The operational issue gate stayed closed throughout testing.

## Manual validation before enabling operational issue

1. In the Safety Engineer session, open Work Permits and inspect all six templates; save and reload a draft of each type and verify its template-specific fields and version.
2. Attempt submission with unanswered mandatory checks; then test `No` and `N/A` without justification. Add a reason for N/A and verify the answer/remarks persist.
3. Verify requester self-approval rejection, independent authorized review, explicit approval permission, Head Admin read-only behavior, and inability to download attachments without an HSE session.
4. Submit as the creator, then review and approve as an independently authorized reviewer when client grants are available. For legacy Active or Suspended demo fixtures, verify Completion Review is required before closure, expired permits have no available actions, and the history shows each successful transition.
5. Confirm issue actions remain unavailable, templates remain DEMO ONLY, and use browser printing to inspect permit details. Do not use these templates to authorize hazardous work.

## Phase 3

### Implemented

- Training and Toolbox Talk sessions now store attendance as person records linked either to an existing active employee or to an external worker's stable reference. External participants do not get WareHub accounts. The API rejects repeated attendee keys in the same session, keeps attendance history and downloadable XLSX records, and retains aggregate/name-only legacy records. Training sessions use Planned, Completed, and Cancelled; old Scheduled rows are presented as Planned. Toolbox talks use Completed; old Recorded rows remain readable as Completed. Upcoming and attendance KPIs exclude cancelled and planned sessions from completed counts. Training person-hours are reported only when attendance identity data is available; legacy aggregate-only data is marked unavailable for distinct participants/person-hours.
- Working-hours records accept actual person-hour totals or calculate equal per-worker regular and overtime hours, enforce worker/hour bounds, keep audit history, reject overlapping daily scopes, and expose filtered daily, monthly, and cumulative totals. Incident-free hours remain unavailable pending client rules.
- SOP records use authenticated PDF storage, draft/review/approval/publication transitions, explicit independent `hse:sop:review` and `hse:sop:publish` grants (or configured reviewer/publisher IDs), approval details, and revision history. Publishing a new revision supersedes the previous published revision while preserving its PDF. Confidential and unpublished SOPs are hidden from Head Admin and other non-Safety-Engineer views. Published SOP references are resolved for permit details; demo permit issue restrictions remain in effect.
- The consolidated report/dashboard reads persisted HSE register and permit data, separates current status snapshots from selected-date metrics, keeps actual and incident-free hours separate, applies status/location/category/company filters, and supports bounded CSV, PDF, and Excel exports under the caller's record visibility. XLSX output now uses correctly namespaced worksheet XML and inert inline text cells. HSE analytics compile without Phase 3-specific TypeScript errors.
- Existing HSE page order, sidebar, register routes, audit logs, notifications, protected file APIs, authentication, and Phase 1/2 workflows were reused. No HSE feature was inserted into WMS transaction stages.

### Database and runtime

- Phase 3 required no database schema changes: participant attendance, hour calculations, SOP approval state, and history use the existing HSE record JSON, attachment, and audit tables. Therefore no migration was applied and no additional migration backup was required. The local PostgreSQL `ams_business` connection was verified by Alembic; current revision remains `hse_phase1_work_permit_enhancement_20261217` (head).
- The pre-existing local backend and frontend were already listening on ports 8000 and 5173. `GET /health` and `GET /` each returned HTTP 200. Startup attempts confirmed both ports were occupied by those running services, so their processes were left in place.

### Verification results

- Backend HSE suite, with `WAREHUB_HSE_LOCAL_TEST=1` against local PostgreSQL and a rollback-only fixture: **32 passed**. It exercised training attendance persistence and duplicate rejection, Toolbox Talk persistence, actual man-hours and duplicate-scope rejection, independent SOP review and publication, SOP revision/superseding and protected files, report metrics/exports, role restrictions, reminders, permit constraints, and existing Phase 1 lifecycle cases. Fixture transactions were rolled back.
- Targeted WMS regression suite (ASN status, Site hierarchy, preassembly receipt QC, Material Packages): **39 passed, 1 skipped**.
- Frontend Vitest: **24 passed across 7 files**.
- Local Chrome Playwright register smoke test: **1 passed**. It loaded the running local frontend and checked register forms and assigned actions using the repository's fixture API route mocks.
- TypeScript check still reports known errors in nullable Work Permit inputs in `hse-workspace.tsx` and duplicate identifiers/methods in the shared `api-client.ts`, plus unrelated existing application errors. No errors remained in the Phase 3 dashboard/analytics, attendance, or register files. These pre-existing errors were not changed as unrelated cleanup.
- The PostgreSQL integration test uses isolated fixture data and exercises the HSE API against the real local database; it also runs the existing production bearer/session resolver checks. A browser session with an actual human Safety Engineer or Head Admin login was not available for manual verification. Playwright's Phase 3 UI data was fixture-mocked.

Changed Phase 3 files include `app/modules/hse/phase2.py`, `registers.py`, `phase3.py`, `exports.py`, `tests/test_hse_registers.py`, `src/components/hse/hse-analytics.tsx`, and the existing Phase 3 register, attendance, API-client, and route changes listed above. No schema migration was added for Phase 3.

### Manual validation checklist for the 12 HSE pages

1. **Dashboard:** select dates and locations; compare period metrics with current status snapshots; follow cards and attention rows into the matching filtered register.
2. **Work Permits:** check all six templates, DEMO ONLY labels, lifecycle permissions/history, expiry and suspension; confirm operational issue remains disabled.
3. **Plant Observations:** assign an action, submit evidence as its assigned staff member, verify, close, and reopen with a reason.
4. **Equipment Master:** create, deactivate/reactivate, inspect QR identity, and confirm certification history remains visible.
5. **Third-Party Inspections:** add pending, passed, failed, expiring, and expired fixtures; verify certificate evidence and reminder behavior.
6. **Incidents & Accidents:** check the authorized investigation flow and confirm Head Admin cannot see restricted details/files or edit records.
7. **Near Miss Reporting:** check the separate near-miss counts, corrective-action workflow, overdue filter, and closure evidence.
8. **HSE Training:** create planned/completed/cancelled sessions, add employees and external workers, reject duplicate attendees, record assessments, and download attendance.
9. **Toolbox Talks:** create a completed talk, record employee/external attendance, search by presenter/topic, filter dates/locations, and inspect history.
10. **Safe Working Man-hours:** test equal-hours and actual-hours calculations, overtime bounds, overlapping scopes, date/company/location filters, and cumulative totals; incident-free hours must read Unavailable.
11. **SOP Management:** upload a test PDF, submit, obtain independent review and explicit publication authority, publish a revision, confirm the old version is retained/superseded, and verify confidential file denial.
12. **Reports & Analytics:** check General HSE Report and each module, active filters, status/date breakdowns, source drill-down permissions, and matching PDF/Excel exports; verify sensitive incident fields are excluded for Head Admin.

### Remaining confirmations and limitations

- Client must provide approved plant SOP documents, reviewer/publisher identities and grants, SOP retention and review policy, and the production confidentiality model. Demo SOP content is not a plant procedure.
- Confirm participant identity/retention policy, training categories and assessment requirements, working-hours reporting scope and overlap rules, and any required contractor reconciliation.
- Confirm inspection reminder thresholds/recipients and required equipment inspection types; incident-free-hour reset criteria and regulatory formulas remain intentionally undefined.
- Actual human-account browser checks for all 12 pages and TypeScript cleanup outside the Phase 3 files remain outstanding. No operational permit issue has been enabled.

## Phase 4 — final integration and security validation

### Evidence-based changes

- Fixed all documented HSE Work Permit input typing errors by normalizing nullable API fields to empty input values. This preserves old records whose newly added fields are null and lets required fields be completed when editing.
- Resolved duplicate shared-client declarations without changing endpoint behavior: procurement `getMaterialRequests` remains distinct from `getAssemblyRequisitionsByStatus`; storage `performBinTransfer` remains distinct from `/api/v1/inventory` `performInventoryBinTransfer`. Removed the duplicate `qr_identifier` property from the bin input type. No call sites in the repository used the renamed duplicate methods.
- Added a local Chrome route smoke test covering the default Dashboard, Work Permits, all nine register pages, and Reports & Analytics. This is route/render verification with API fixtures, not evidence of authenticated production-data browser use.
- No schema migration or data change was needed for Phase 4.

### Page-by-page validation matrix

Data source map: Work Permits use `PermitTemplate`, `WorkPermit`, `WorkPermitHistory`, and protected `HseAttachment` rows. The nine register pages use `HseRecord`; related equipment/inspection and SOP revision links use `related_id`; uploads use `HseAttachment`; workflow changes use `SystemAuditLogModel`. Attendance is stored with HSE records and employee selection resolves `UserAccountModel`; daily man-hours use the HSE record scope key; inspection reminders use deduplicated `NotificationModel` rows. Dashboard and Reports read these same persisted sources. No duplicate Phase 4 tables were introduced.

| HSE page | Source/API and access path | Automated evidence | Phase 4 status |
| --- | --- | --- | --- |
| Dashboard | `/hse` → HSE `/reports?snapshot=true`; Safety Engineer and Head Admin read access | Report/KPI API exercised against PostgreSQL; route loads with fixture data | **Partial** — no live human-account dashboard comparison |
| Work Permits | `/hse?tab=permits`; `/templates`, `/permits`, `/permits/{id}`, `/transition`; Safety Engineer read/write, Head Admin read-only | Lifecycle, DEMO ONLY rejection, expiry, independent approval, history and protected attachment API tests; route loads | **Partial** — no authorized human browser run; operational issue is intentionally disabled |
| Plant Observations | `/registers/observations`, `/records/{id}/transition`, assigned evidence API | PostgreSQL create, overdue, assignment, evidence, verification, closure, reopen, ownership and file-denial checks | **Implemented but Unverified** — full staff browser workflow not run |
| Equipment Master | `/registers/equipment`, `/equipment-qr`, `/records/{id}` | PostgreSQL create/edit, QR identity, active/inactive and inspection history checks | **Implemented but Unverified** — human browser/physical QR check not run |
| Third-Party Inspections | `/registers/inspections`, linked equipment and file APIs; reminder scheduler | PostgreSQL validity, certificate evidence, renewal, expiry and idempotent reminder checks | **Implemented but Unverified** — scheduled production delivery and client inspection matrix unconfirmed |
| Incidents & Accidents | `/registers/incidents`, transition and protected file APIs | Role tests confirm Head Admin cannot edit or fetch sensitive details/files; investigation and closure exercised | **Implemented but Unverified** — actual Head Admin browser view not run |
| Near Miss Reporting | `/registers/near-misses`, transition and assigned evidence APIs | Separate counts, assignment, evidence, verification, closure and reopen exercised | **Implemented but Unverified** — staff browser workflow not run |
| HSE Training | `/registers/training`, `/attendance/employees`, `/attendance/history`, attendance XLSX | PostgreSQL employee/external participant persistence, duplicate rejection, status and report metrics exercised | **Implemented but Unverified** — manual attendance/edit/export interaction outstanding |
| Toolbox Talks | `/registers/toolbox`, attendance history and XLSX | Shared attendance API, legacy status compatibility, role checks and API persistence exercised | **Implemented but Unverified** — manual talk search and attachment interaction outstanding |
| Safe Working Man-hours | `/registers/hours`, `/reports` | Actual totals, bounds, overlapping scope rejection, date metrics and filtered exports exercised | **Implemented but Unverified** — client must confirm overlap/reporting scope |
| SOP Management | `/registers/sops`, transition and protected file APIs | Independent reviewer/publisher permissions, approval, revision/superseding, visibility and protected download exercised | **Implemented but Unverified** — client approval policy and authorized human accounts unavailable |
| Reports & Analytics | `/reports` with module/date/location/status/category/company filters; CSV/PDF/XLSX | General/module report metrics and scoped exports exercised against PostgreSQL; Excel package structure tested | **Partial** — human drill-down/export verification outstanding; facility row scope is not defined |

The browser test covers route rendering and empty/loading-to-content behavior with mocked responses. PostgreSQL integration tests exercise real persistence using unique fixture data and rollback-only transactions. No real human credentials were supplied, so live Safety Engineer and Head Admin sign-in, full CRUD through a human browser, and all-page refresh persistence remain **Implemented but Unverified**.

### Security and integration findings

| Requirement | Status | Evidence / limitation |
| --- | --- | --- |
| HSE page access and direct route guard | **Verified in code/tests; browser-unverified** | `/hse` routes through `requireRouteAccess`; only Safety Engineer and Head Admin reach it. Assigned-action UI requires authentication and the backend limits its APIs to assigned staff. |
| HSE API role restrictions | **Verified** | Backend role guards and persisted-session tests cover unauthenticated denial, unauthorized role denial, Head Admin write denial, and staff assigned-action ownership. |
| Head Admin read-only and sensitive data | **Verified at API level** | HSE paths are GET/HEAD-only in the administrative scope; incident contents/files and attendance records are restricted in the HSE API tests. |
| Organizational/facility record scoping | **Blocked** | Current HSE records store plant/area/location values but HSE queries do not bind records to an authorized facility/organizational scope. The user/account model has no HSE scope policy. A client-approved mapping and access policy are required; no scope behavior was invented. |
| Protected evidence and SOP files | **Verified at API level** | Files are served through authenticated HSE endpoints; role restrictions and confidential/unpublished SOP filtering are exercised. |
| Independent approval and verification | **Verified at API level** | Permit creator/reviewer separation, explicit approval grants, corrective verification, and independent SOP review/publication are tested. |
| DEMO ONLY permit issue | **Verified** | Issue/activate/resume actions are denied by backend transition rules even for a fixture identity carrying issue permission; frontend receives no available issue action. |
| Cross-module HSE relationships | **Verified at API level** | Corrective action/evidence, incident and near-miss separation, equipment certificate history/reminders, permit certification lookup, training attendance, SOP revisions, and hour/report metrics are exercised in PostgreSQL integration tests. |
| Existing WMS behavior | **Targeted regressions pass; full suite has one fixture failure** | Targeted ASN, Site hierarchy, preassembly receipt QC and Material Packages suite passes when its opt-in database test is enabled. Full suite failure is in `test_site_manager_and_engineer_operate_with_persisted_sessions`: its SQLite fixture lacks `assembly_receipt_inspection`, which `start_production` queries. No WMS business logic was changed for Phase 4. |

### Phase 4 commands and actual results

- `npx tsc --noEmit --pretty false`: **failed repository-wide** on existing errors in Journey components, secure assistant, admin/dock/GRN/inventory/receiving/supplier routes. There are **no remaining diagnostics** in `hse-workspace.tsx` or `api-client.ts`; Phase 3 HSE analytics/register files also remain clear. No errors were suppressed.
- `npm run build`: **passed** when rerun outside the filesystem sandbox. The first sandboxed run failed at Nitro file tracing with `EPERM readlink C:\Users\pavan`; the successful build produced client and server outputs. Existing large-chunk advisory remains.
- `npm test -- --run`: **24 passed across 7 files**.
- `$env:HSE_BROWSER_EXECUTABLE='C:\Program Files\Google\Chrome\Application\chrome.exe'; npx playwright test tests/e2e/hse-phase2-local.spec.ts --project=chromium --reporter=line`: **2 passed**. One test covers five existing Phase 2 register forms/assigned action; the added test loads all 12 HSE routes with mocked APIs.
- `$env:WAREHUB_HSE_LOCAL_TEST='1'; ..\.venv\Scripts\python.exe -m pytest tests/test_hse_registers.py tests/test_hse_permits.py -q -rs -p no:cacheprovider`: **32 passed** against local `ams_business`, using isolated rollback-only data.
- `$env:WAREHUB_PREASSEMBLY_LOCAL_TEST='1'; ..\.venv\Scripts\python.exe -m pytest tests/test_asn_status_resolution.py tests/test_site_hierarchy_scoping.py tests/test_preassembly_receipt_qc.py tests/test_material_packages.py -q -rs -p no:cacheprovider`: **40 passed**. The previously skipped preassembly test ran against its rollback-only fixture and passed.
- Full `$env:WAREHUB_HSE_LOCAL_TEST='1'; ..\.venv\Scripts\python.exe -m pytest tests -q -rs -p no:cacheprovider`: **187 passed, 5 skipped, 1 failed**. The failure is the incomplete SQLite schema described above. Skip reasons: the GRN document download test requires a separately designated test PostgreSQL URL; two QR PostgreSQL tests require explicit opt-in; the system-admin PostgreSQL test requires a disposable database. Those tests were not pointed at the operational local database.
- The local app remained on ports 8000/5173 and returned HTTP 200 for backend `/health` and frontend `/`. Alembic remains at `hse_phase1_work_permit_enhancement_20261217` (head); no Phase 4 migration was applied.

### Deployment readiness and remaining validation

**Not ready for production permit operation.** DEMO ONLY templates and the operational issue gate remain disabled. Facility-level HSE access policy, client-approved SOPs/permit checklists, approver/issuer identities, reminder thresholds/inspection matrix, incident-free-hours rules, and participant data policy still require client decisions. A human-account browser pass for all pages and documents remains outstanding. The repository-wide TypeScript check and one unrelated full-suite test fixture failure also remain open; targeted WMS regressions and the production build pass.

Manual Phase 4 completion checklist:

1. Using authorized Safety Engineer and Head Admin accounts, open each of the 12 pages; verify the correct landing/navigation and confirm Head Admin cannot mutate records.
2. Create unique test records across registers, refresh, and verify persistence; test required fields, invalid/duplicate data, search, filters, pagination, evidence uploads, and downloads. Remove only those explicitly created test fixtures if cleanup is needed.
3. Verify dashboard figures and drill-downs against the same authorized persisted records and date filters; compare CSV/PDF/XLSX content with those filters.
4. As a separately assigned staff user, submit corrective evidence and verify that unrelated records/files cannot be accessed. As independent authorized reviewers, test SOP and permit review permissions; confirm real permit issue remains unavailable.
5. Confirm with the client the plant/facility scope policy before granting HSE users access to facility-specific records. Do not treat the current global Safety Engineer/Head Admin role checks as row-level facility authorization.
6. Provide an isolated PostgreSQL test URL for GRN document authorization and system-admin/QR opt-in tests, and correct the SQLite assembly receipt inspection fixture before requiring a clean full backend suite.

## Phase 5 — operational readiness assessment

### Status: operational issuance blocked; safe implementable work completed

No operational permit was enabled and no `DEMO ONLY` restriction or banner was removed. The six current templates are still provisional examples. The code has no approved checklist/prerequisite matrix, facility authorization mapping, or configured real approver/issuer accounts. The Phase 5 acceptance rule expressly requires those controls before issuance. Removing the backend veto or changing any template to operational would therefore bypass unresolved safety and access requirements.

The request for actual operational workflows is **Blocked** for permit issue/activation across all six types. Existing draft creation, submission, review, approval, return/rejection, suspension, expiry, completion review and closure remain demo-scope workflows. Existing states use `Authorized Issue` rather than the proposed `Issued`; retain the established label until the client approves lifecycle terminology and transition responsibilities. Existing demo records remain read-only classified as `demo_only` in the API and are never converted to operational authorization.

### Implementable Phase 5 change

- Added role-scoped, idempotent hourly in-app reminders for overdue observation, incident, and near-miss corrective actions. The reminder uses the existing target date and non-closed state rules, emits only the record number and due date, and links to the source register. Repeated scheduler executions do not create another reminder for the same record/due date/role. The HSE dashboard now displays these separately from inspection expiry reminders. HSE reminder types remain excluded from the general WMS notification feed. Existing inspection expiry reminders and permit certification lookup remain unchanged.
- Added tests that exercise all six DEMO ONLY template types, each denial of an authorized-issue request, the persisted template catalog flags, and duplicate suppression for overdue-action reminders.
- Files changed for Phase 5: `app/modules/hse/reminders.py`, `app/modules/hse/phase2.py`, `app/modules/notification/infrastructure/api/router.py`, `tests/test_hse_permits.py`, `tests/test_hse_registers.py`, `src/components/hse/hse-analytics.tsx`, `src/lib/hse.ts`, and this tracker. No schema migration was required.

### Source-of-truth findings and role matrix

| Actor | Existing HSE access | Phase 5 operational scope |
| --- | --- | --- |
| Safety Engineer | HSE read/write; permit creator actions; approval/review only when explicit `hse:permit:approve` arrives in authenticated permissions; SOP review/publication similarly requires explicit grants/configuration | No facility scope is attached to the account. Permit issue is blocked even if a fixture has `hse:permit:issue`. |
| Head Admin | HSE read-only monitoring; sensitive incident and participant data/files restricted | No HSE mutation, permit approval or permit issue. No facility-level view policy is defined. |
| Assigned site/warehouse staff | Only the existing assigned corrective-action evidence endpoints, subject to record assignment and staff session | No general HSE register or permit access. |
| System Admin | Technical responsibilities | No operational HSE approval or issue capability is added. |

The permit approval permission is consumed from the authenticated principal; the staff account page-permission editor does not currently define a facility-bound HSE approval/issuer assignment workflow. The database template has `approved_by`/`approved_at` columns, but there is no controlled template approval API or client-approved approver mapping. The unconditional demo issue veto is an additional backend safeguard.

### Facility authorization investigation and minimum proposal

- `WarehouseModel` (`warehouse_configuration`) is constrained to one active singleton warehouse and represents the warehouse, not an approved corporate HSE facility hierarchy. `UserAccountModel.warehouse_ref_id` is therefore not a reliable multi-facility HSE assignment.
- `AssemblyProjectModel`, `AssemblyUnitModel`, and `SiteEngineerUnitAssignmentModel` provide project/unit access for Site Engineers. They do not assign Safety Engineers or Head Admins, and their scope belongs to Assembly. Reusing them for permits would make HSE dependent on an unrelated workflow and would not establish plant-to-facility identity.
- HSE records currently hold plant/area/location text values; they do not have a canonical facility foreign key or row-level scope policy. There is no approved existing relationship to reuse. Current Safety Engineer and Head Admin reads are role-wide.
- Minimum design for client approval before implementation: (1) agree the canonical facility master and its mapping to existing plant/warehouse/site/project data; (2) add a facility identifier and active assignments for existing staff accounts, with explicit rules for Head Admin monitoring; (3) add nullable facility IDs to HSE records and permits, keep historical demo records unmapped/non-operational unless an exact mapping is approved, and scope lists, detail, files, reports, notifications, transitions, and exports consistently; (4) bind approve/issue capabilities to named authorized people and facility, preserving independent approval and audit history. No new role is proposed. Do not map free-text plant names automatically.

### Permit readiness by type

| Permit type | Current state | Client decisions needed before operational enablement |
| --- | --- | --- |
| Cold Work | DEMO ONLY; generic example checklist | Approved scope/hazard checks, required controls/evidence, responsible approver and facility assignment |
| Work at Height | DEMO ONLY; example access/fall protection and rescue references | Applicable height definition, competency, fall-protection/rescue requirements and equipment validity rules |
| Hot Work | DEMO ONLY; example fire-watch/control references | Fire-risk controls, fire-watch authority, required evidence and any gas-test/area rules |
| Lifting Work | DEMO ONLY; example lift/equipment/team fields | Lift-plan requirements, equipment/certificate matrix, lifting-role competencies and approval authority |
| Energy Isolation / LOTO | DEMO ONLY; example isolation/verification references | Energy-source identification, isolation/verification process, group isolation/restoration and authority rules |
| Energized Electrical Work | DEMO ONLY; example justification/competency/circuit fields | Conditions permitting energized work, qualification/authorization proof, electrical controls, emergency arrangements and approval authority |

These rows identify unresolved decisions; they do not prescribe safety procedures or thresholds. Existing associated-equipment certification information is informational only. No approved matrix connects permit types to required inspection types. Training attendance is not a competency/certification register. Supporting-file requirements, emergency arrangements, extensions/revalidation rules, permit expiry notification recipients, and independent issuer assignments are also not approved. Consequently, backend issue validation cannot safely be completed from current data.

### Phase 5 verification

- HSE backend: `$env:WAREHUB_HSE_LOCAL_TEST='1'; ..\.venv\Scripts\python.exe -m pytest tests/test_hse_permits.py tests/test_hse_registers.py -q -p no:cacheprovider` — **38 passed** against local PostgreSQL with rollback-only fixtures. Includes all six template issue-denial cases, historic demo serialization, overdue notification record creation/idempotency, and the existing HSE register/permit checks.
- WMS regressions: `$env:WAREHUB_PREASSEMBLY_LOCAL_TEST='1'; ..\.venv\Scripts\python.exe -m pytest tests/test_asn_status_resolution.py tests/test_site_hierarchy_scoping.py tests/test_preassembly_receipt_qc.py tests/test_material_packages.py -q -p no:cacheprovider` — **40 passed**. The preassembly test ran against its rollback-only PostgreSQL fixture.
- Frontend Vitest — **24 passed across 7 files**.
- Local Chrome Playwright — **2 passed**. One checks existing register forms/assigned-action UI; one loads all 12 routes. Both use fixture API responses. No actual employee credentials were available, so this is not live authenticated data verification.
- Production build — `npm run build` passed outside the sandbox after sandboxed Nitro tracing failed with `EPERM readlink C:\Users\pavan`.
- TypeScript — Phase 4 fixes remain effective: no diagnostics in HSE components or `api-client.ts`. Repository-wide checking still fails on unrelated Journey, secure assistant, admin, dock, GRN, inventory, receiving, and supplier files; no errors were suppressed.
- No Phase 5 migration was applied; local database revision remains `hse_phase1_work_permit_enhancement_20261217` (head). No destructive database operation was performed.
- Permit notices for submission/review/approval/issue/suspension/closure were not added: no authorized facility approvers/issuers or recipient policy exists, and operational issue is disabled. In-app reminder record creation was verified; email/external delivery is not configured or claimed.

### Phase 5 acceptance status

| Acceptance item | Status |
| --- | --- |
| Preserve existing HSE pages and demo workflows | **Verified** by HSE route/API tests; all demo issue paths remain denied |
| Distinguish and preserve historical demonstration permits | **Verified for current data**: templates remain `demo_only`; permit API serialization remains demo-only; no conversion performed |
| Actual permit issuance | **Blocked** pending approved safety controls, facility scope, and named independent approvers/issuers |
| Facility-level record authorization | **Blocked** pending facility master and client scope policy |
| Equipment, training, isolation, and emergency prerequisites | **Blocked** pending approved per-type relationship/validation rules |
| Permit extension/revalidation | **Blocked** pending approved extension policy |
| Overdue corrective-action notifications | **Verified at notification-record level**; in-app only, duplicate-safe |
| Permit lifecycle notices and delivery channels | **Blocked** pending recipients and delivery policy; no email delivery is claimed |
| Production readiness | **Not ready**. Keep all six permit types DEMO ONLY and issuance disabled. |

### Decisions required to continue operational enablement

1. Identify the canonical facility/plant master and whether it maps to warehouse sites, assembly projects/units, or another source. Define Head Admin cross-facility read rules and Safety Engineer assignment rules.
2. Approve each permit type's checklist version, mandatory evidence, equipment certification relationships, training/competency requirements, isolation/emergency checks, and revalidation/extension rules.
3. Name facility-bound independent reviewers, approvers, and issuers; approve how the existing explicit permissions are granted and revoked.
4. Approve permit expiry and lifecycle notification recipients/channels, retention policy, and distinguish approval, issuance, and active-work semantics (`Authorized Issue` versus `Issued`).
5. Provide authorized test accounts and a disposable PostgreSQL database for live browser and migration acceptance. Do not run the GRN/system-admin/QR opt-in database tests against `ams_business`.

## Chakan Plant client requirement gap analysis

### Executive summary

The repository has a real HSE module with 12 navigable pages, PostgreSQL-backed permit and HSE register records, role checks, audit history, protected attachments, reporting, and rollback-only integration coverage. Presence of the page/model alone does not establish production readiness: browser verification uses API fixtures, facility row scoping is absent, the equipment list is manually entered rather than reconciled to a complete plant asset source, and SOP functionality has not been populated/validated against the plant's full controlled document set.

The most important distinction is the Work Permit System: six permit templates and a tested draft/review/approval lifecycle exist, but every template is explicitly DEMO ONLY and backend authorize/activate/resume actions are denied unconditionally. There are no client-approved per-type prerequisites, facility authorization, or real approver/issuer assignments. Operational permit use is therefore **Implemented but Operationally Blocked**. Do not remove the warning or issue gate based on this analysis.

The independent Toolbox Talks register does exist (`module="toolbox"` in the HSE record register). Inspection validity and dashboard alerts are backed by persisted data, but the hourly notification job only creates notifications for certificates currently classified `Expiring Soon`; expired certificates appear in register/dashboard attention metrics but do not get an expired notification from that scheduler. Notifications are in-app and role-scoped; email/external delivery is not established.

### Requirement-by-requirement gap matrix

| Client requirement | Frontend page/component | Backend API/service and data model | Existing tests/evidence | Classification and gap |
| --- | --- | --- | --- | --- |
| Cold Work Permit | Work Permits — `HseWorkspace` | `/templates`, `/permits`, `/permits/{id}`, `/permits/{id}/transition`; `PermitTemplate`, `WorkPermit`, `WorkPermitHistory` | `test_hse_permits.py` exercises lifecycle and demo denial; `test_hse_registers.py` checks live catalog has six demo templates | **Implemented but Operationally Blocked** — generic demo checklist only; no approved cold-work requirements or facility/approver mapping |
| Work at Height Permit | Same shared `HseWorkspace` dynamic form | Same permit APIs/models; type field schema is stored on `PermitTemplate` | Template/lifecycle fixture coverage, but no type-specific operational safety assertion | **Implemented but Operationally Blocked** — example access/fall-protection/rescue fields are not approved plant requirements |
| Hot Work Permit | Same shared `HseWorkspace` | Same permit APIs/models | Template fixture is confirmed demo-only; no approved hot-work workflow test | **Implemented but Operationally Blocked** — fire-watch/control examples only; client rules and approval authority missing |
| Lifting Work Permit | Same shared `HseWorkspace` | Same permit APIs/models | Template fixture is confirmed demo-only; no operational lifting prerequisite test | **Implemented but Operationally Blocked** — lifting equipment/personnel fields exist, but no lift-plan, certification or competency matrix |
| Energy Isolation / LOTO Permit | Same shared `HseWorkspace` | Same permit APIs/models | Template fixture is confirmed demo-only; no operational isolation validation test | **Implemented but Operationally Blocked** — references and verification fields exist; isolation authority/restoration procedure is unapproved |
| Energized Electrical Work Permit | Same shared `HseWorkspace` | Same permit APIs/models | Template fixture is confirmed demo-only; no operational electrical authorization test | **Implemented but Operationally Blocked** — qualification/circuit fields are examples; energized-work exception and controls are undefined |
| Common permit form and checklist | `hse-workspace.tsx`; `PermitDetail` types in `lib/hse.ts` | `PermitInput`, `_apply_form`, `PermitTemplate.checks`/`field_schema`; permit and history tables | Permit API tests cover dynamic answers, mandatory checks, sign-off, invalid transitions, history and attachments | **Implemented but Not Fully Verified** — actual client master-data selection, plant references, document set and real-user refresh/browser flows are unverified; existing location fields are text, not validated plant records |
| Permit review, approval, issue and close | `HseWorkspace` status/action menus | `ALLOWED_TRANSITIONS`, `_action_denial`, `_available_actions`; explicit `hse:permit:approve`/`hse:permit:issue`; `WorkPermitHistory` and audit log | `test_hse_permits.py` checks transition matrix, self-approval and DEMO ONLY issue denial | **Implemented but Operationally Blocked** — review/approval demo flow is testable; issue/activate/resume are denied for every permit; no extension/revalidation flow or production permission provisioning |
| Unsafe act/unsafe condition reporting | Plant Observations — `HseRegister`/`RecordForm` | `/registers/observations`, `/records/{id}`, `/transition`; `HseRecord`, `HseAttachment`, audit log | PostgreSQL register test covers create, overdue, assignment, evidence, verification, closure/reopen and unauthorized assignee file access | **Implemented but Not Fully Verified** — database API workflow exercised; no live human browser or facility-level authorization test; no separate acknowledgement action |
| Observation tracking, responsibility and closure | Same register plus `HseAssignedActions` | Assigned-action list/evidence endpoints; `_assignee_id` references active `UserAccountModel`; `HseRecord.data` workflow history/audit | `test_hse_registers.py` checks ownership, outsider denial, evidence and verification | **Implemented but Not Fully Verified** — assignment is to an active WareHub staff account; legacy free-text responsibility requires staff username before action submission; no facility row scope |
| Third-party inspection records and validity | Third-Party Inspections — `HseRegister` | `/registers/inspections`, linked `related_id` equipment record, certificate attachment; `visible_status` derives validity | Parameterized validity tests plus PostgreSQL passed/failed/renewal/file tests | **Implemented but Not Fully Verified** — validity and renewals are present; actual plant certificate inventory and required-inspection matrix are not supplied |
| Upcoming inspection alerts | Dashboard/Reports `HseAnalytics`; inspection attention/notification lists | `reminders.py` scheduler and `NotificationModel`; dedupe key contains inspection, expiry, interval and role | Rollback-only scheduler test invokes repeated runs and checks one reminder per target role/key | **Implemented but Not Fully Verified** — in-app notification records are deduplicated and upcoming windows are exercised; live hourly service delivery and recipients are not human-account verified |
| Expired inspection alerts | Inspection attention table and dashboard metrics | `visible_status` and `report_attention` expose `Expired`; reminder generator selects only `visible_status == "Expiring Soon"` | Expired validity and report status are tested; no expired notification test/path | **Partially Implemented** — expired records show in the application, but the scheduled notification job does not generate an expired-certificate notification |
| Dashboard: man-hours, training, toolbox | HSE Dashboard/Reports — `HseAnalytics` | `/reports`, `report_metrics`, `attendance_metrics`; `HseRecord` JSON | PostgreSQL test checks person-hour and attendance metrics, including legacy/unavailable behavior | **Implemented but Not Fully Verified** — computed from persisted records; live plant totals/reconciliation and human-user drill-downs are unverified; incident-free hours intentionally remain unavailable pending client rules |
| Dashboard: permit status | Same `HseAnalytics` plus Work Permits workspace | `/reports` combines `WorkPermit` with HSE records; statuses are derived from stored validity/state | Permit lifecycle tests and report integration exercise counts/filters | **Implemented but Not Fully Verified** — current persisted status reporting exists; no production permits can exist and the browser uses fixtures |
| Dashboard: near misses and incident/accident statistics | Same `HseAnalytics` | `/reports`, `report_metrics`; separate `HseRecord.module` values and stored classification | PostgreSQL integration asserts incident and near-miss counts remain separate; sensitive Head Admin view is tested | **Implemented but Not Fully Verified** — counts are persisted-data based; no approved regulatory/compliance formula or facility scoping |
| Dashboard: observations and compliance status | Same `HseAnalytics` | `/reports` and register KPIs; `HseRecord`, audit closure timestamps | Observation API metrics and transitions are covered in PostgreSQL integration | **Partially Implemented** — open/overdue/verification/closed status is calculated; this is not a plant compliance assessment or compliance percentage |
| Complete equipment/machinery inventory | Equipment Master — `HseRegister` | `/registers/equipment`; `HseRecord(module="equipment")`, attachments | PostgreSQL test covers create/edit and status changes | **Partially Implemented** — supports a manually populated HSE equipment list; no import/source reconciliation proves it contains the complete Chakan fleet, and it is separate from Warehouse/Inventory assets |
| Unique equipment tracking ID | Equipment Master details/QR lookup | Generated `EQ-…` record number, `/equipment-qr`, equipment `HseRecord.id` | PostgreSQL test checks unique generated IDs, QR lookup, deactivate/reactivate identity | **Implemented and Verified at API level** — unique persisted HSE ID and lookup tested; physical label print/scan against actual equipment remains unverified |
| Equipment inspection/certification history | Equipment detail and inspections register | Inspection `HseRecord.related_id` → equipment; latest completed inspection grouping in `equipment_certifications` | Renewal history, failed/latest validity and Work Permit informational lookup exercised | **Implemented but Not Fully Verified** — linked history works; required certificate type per asset and operational permit blocking rules are absent |
| Separate Toolbox Talk register | Toolbox Talks — `HseRegister(module="toolbox")`, `AttendanceEditor` | Generic register endpoints `/registers/toolbox`, attendance/history/XLSX; `HseRecord` and `_attendance` | PostgreSQL test creates Toolbox Talk record; shared attendance code prevents duplicates and preserves external workers | **Implemented but Not Fully Verified** — it is a distinct HSE page/module and persisted register, though stored in the shared `hse_record` table rather than a dedicated table; actual presenter search/history/download workflow needs human browser validation |
| Manage all plant SOPs/documents | SOP Management — `HseRegister`, `RecordDetails` | `/registers/sops`, `/records`, transition and protected file APIs; SOP rows in `HseRecord`, PDF in `HseAttachment` | PostgreSQL test uploads a fixture PDF, checks access and creates a second revision | **Partially Implemented / Blocked by Client Decision** — document workflow exists, but repository tests only fixture documents; no full Chakan SOP corpus, approved retention policy or completeness source was provided |
| SOP review, approval, publication, version history | SOP detail/action UI | `next_sop_status`, explicit `hse:sop:review`/`hse:sop:publish`, related revision records, audit log | Rollback-only test follows Draft → Under Review → Approved → Published, then publishes a new revision and checks Superseded history | **Implemented but Not Fully Verified** — API workflow and previous file retention are tested; real grant provisioning, human reviewer separation, complete library, bulk import, and actual publication policy remain unverified. Reviewer must differ from submitter; code does not require publisher to differ from reviewer |

### Existing functionality and integration boundaries

- **Dashboard source:** `/reports` queries persisted HSE register rows and Work Permits, calculates period metrics and a separate current snapshot. It distinguishes incident-free hours as unavailable. The API integration test checks representative records in a rollback-only PostgreSQL transaction; the browser route test mocks the API and does not validate live UI totals.
- **Equipment/inspection:** HSE equipment has a unique HSE tracking number and its own QR identity. Inspection records link to HSE equipment and preserve renewal history. Permit details display matching HSE equipment certificates as informational data only; there is no approved required-certificate matrix and permit issue does not validate certification.
- **Training/competency:** attendance records can refer to existing employee accounts or external workers without creating accounts. There is no competency/certificate model linking training to permit-type qualifications.
- **SOP/permit:** permit template `field_schema` can contain SOP references and permit detail can resolve published revisions. The current template API hides those references, and there is no client-facing controlled template editor/approval workflow to configure them.
- **Scope/organization:** HSE reads are role-wide for Safety Engineer and Head Admin. HSE rows contain text plant/area/location, not a facility foreign key. Existing Site Engineer unit assignments are assembly-specific and do not assign Safety Engineers. Current Warehouse configuration is a singleton, so it does not provide an approved Chakan/multi-facility scope relationship.
- **Notifications:** scheduled expiry and overdue-action notifications create deduplicated, role-scoped records in the existing in-app notification table. No email/external delivery is implemented or verified. Permit lifecycle notices are absent; recipient assignment is undefined. Expired certificates appear as dashboard/register attention but are not emitted by the scheduler as expired notifications.
- **Tests:** `tests/test_hse_permits.py` covers the lifecycle matrix, demo restrictions and authorization using SQLite/API fixtures, including each of six demo template types. `tests/test_hse_registers.py` is the opt-in rollback-only local PostgreSQL integration test for register/API persistence, privacy, reminders, attendance, man-hours, SOP revisions and permit equipment lookup. `frontend/tests/e2e/hse-phase2-local.spec.ts` checks existing register forms/assigned actions and all 12 route renders with fixture API responses. `frontend/tests/hse-permit-lifecycle.test.tsx` covers permit UI lifecycle actions. These tests do not substitute for authorized human-account Chakan UAT.

### Client decisions and technical dependencies

1. **Canonical site/facility model:** specify whether the authorization boundary is Chakan plant, warehouse, project, unit, or another facility record; provide stable IDs and the source-of-truth mapping. Define Head Admin monitoring scope and which existing Safety Engineer accounts are assigned to which facilities.
2. **Permit policy for each of the six types:** approve checklist questions/version, hazards and mandatory evidence, competent-person requirements, inspection certificate relationships, emergency/isolation arrangements, review/approval/issue responsibilities, permit validity, extension/revalidation, closure and retention. The current example schemas are not substitutes for these decisions.
3. **Authorization provisioning:** name independent reviewer/approver/issuer accounts and approve a facility-bound grant/revocation mechanism. Current `hse:permit:approve` and `hse:permit:issue` checks rely on authenticated permissions; normal staff-account administration does not currently offer an HSE facility-bound grant workflow.
4. **Equipment master integration:** provide the canonical equipment/machinery inventory and asset identifiers; decide whether HSE should reconcile with another asset master or remain a separately maintained register. Provide per-equipment required inspection/certificate types.
5. **SOP library:** provide the complete controlled Chakan SOP corpus, document owners, categories, revisions/effective dates, confidentiality labels, review cadence, reviewer/publisher grants, superseding/archival and retention rules.
6. **Notifications:** identify individual/role recipients for each permit transition, expired certificates and corrective action; approve in-app/email channels, escalation and acknowledgement semantics. Email delivery must be implemented and verified separately if required.
7. **HSE metrics:** confirm incident/accident classification and any approved compliance/incident-free calculations. No compliance rate or incident-free formula should be inferred from raw records.

### Recommended implementation roadmap

| Priority | Work package | Gate/dependency |
| --- | --- | --- |
| 0 | Client decisions and sign-off for canonical facility, six permit workflows, roles/approvers, equipment certificate matrix, SOP corpus, reminders and metrics | Required before any operational issue is enabled |
| 1 | Add approved facility master/assignments and facility IDs to HSE records/permits; scope API lists, details, documents, transitions, reports, notifications and exports. Preserve unmapped historical demo records without guessing from free text. | Requires agreed master mapping and migration tested on disposable PostgreSQL |
| 2 | Convert approved template versions to operational readiness with per-type backend prerequisite validators; add historical permit provenance/approval audit controls and compatibility rules. Keep each unapproved type blocked independently. | Requires signed checklist/prerequisite and authority matrix |
| 3 | Provision facility-bound independent review/approval/issue permissions; validate concurrent transitions, duplicate issuance, expiry, suspension, extension/revalidation and closure. | Requires named test users and approved lifecycle terminology/policy |
| 4 | Reconcile the complete plant equipment list, inspections/certifications and SOP corpus; verify secured document migration and revision continuity. | Requires authoritative equipment/SOP source files and retention rules |
| 5 | Complete role-specific permit/corrective/inspection notification delivery, dashboard reconciliation, and 12-page human-account browser UAT. | Requires recipient/channel policy and Safety Engineer, Head Admin, reviewer, issuer and assigned-staff test accounts |

### Manual test scenarios for partial/blocked features

1. **Work Permits — each of six types:** verify DEMO ONLY remains visible and every direct authorize/activate/resume API call fails even with a fixture issue grant. Once client approves a type, test its mandatory evidence, missing/invalid prerequisites, creator self-approval denial, independent review/approval, expiry, suspension, extension revalidation, closure, concurrent duplicate issue and complete user/timestamp/remarks history. Never use current templates for real work.
2. **Facility scope:** create two disposable facility assignments and same-shaped records in each. Confirm assigned Safety Engineer can see/download/transition only in assigned scope; cross-facility ID/file/report/export access fails; Head Admin follows approved monitoring policy; legacy unmapped demos never become operational through a guessed plant-name match.
3. **Observations/corrective actions:** test unsafe act and condition creation, mandatory input errors, assignment to an active user, staff acknowledgement/evidence, outsider evidence/file denial, correction return, independent verification, closure/reopen, overdue dashboard and duplicate reminder suppression.
4. **Third-party inspections:** link each test certificate to a fixture equipment record; check future-valid, expiring today/window, past-expired, failed and pending statuses; verify report attention and latest certification. Run the scheduler twice and assert one in-app record per key. Confirm expired notifications after that requirement is implemented. Check no unrelated location sees it.
5. **Dashboard metrics:** seed isolated records for each HSE module, compare every KPI/trend to direct database counts, apply date/location filters, distinguish current snapshots from period metrics, drill to source rows, and confirm no mock/fixture values appear in a live authorized session.
6. **Equipment inventory:** reconcile every supplied Chakan asset against the register; test duplicate identifiers, create/edit/deactivation, tracking ID/QR persistence, certificate renewals, required inspection types and document authorization. Confirm the list is complete against the approved source, not merely populated.
7. **Toolbox Talks:** create, edit and refresh a talk; search by topic and presenter; filter date/location; record employee/external attendees; reject duplicates; inspect participant history and XLSX content/authorization.
8. **SOP library:** import the supplied complete SOP corpus; verify revision/effective/review dates and unique versions; exercise independent reviewer/publisher grants, confidential/draft visibility, authenticated PDF preview/download, new revision/superseding, retention of prior files and overdue/upcoming review metrics.
9. **Reports/notifications:** compare CSV/PDF/XLSX filters and totals against authorized source rows; confirm sensitive fields and out-of-scope facilities are omitted. Check alert target, recipient, duplicate behavior, acknowledgement, delivery channel and retry separately; do not infer email delivery from a notification row.

## Phase 1B — facility data inventory and migration readiness

**Assessment status: NOT READY FOR FACILITY IMPLEMENTATION.** The investigation is documented in [`HSE_FACILITY_DATA_INVENTORY.md`](HSE_FACILITY_DATA_INVENTORY.md). It used only the verified local `ams_business` database at loopback with read-only transactions; no Azure/production database was accessed and no migrations or data writes were performed.

- Local inventory found 0 work permits, 0 HSE register rows across all nine modules, 0 attachments, 0 permit history rows, 6 shared permit templates, 48 HSE audit rows, and 0 HSE-typed notifications.
- None of the 48 audit target references matched a current HSE permit/register number. Their original facility association is not established.
- Empty business tables mean location quality and relationship integrity could not be evaluated on representative records; zero missing/orphan findings are not evidence of populated-data quality.
- Canonical facility source/IDs, user assignment and role policies, shared-data rules, and unmapped historical-data policy remain blockers. No text-based facility assignment was made.
- No application code or database records were changed, and no migration was created or executed for Phase 1B.

## Phase 1C — Chakan client decisions and data readiness

**Status: OPEN — client decisions and authoritative source data remain outstanding.** The decision register is [`HSE_CHAKAN_CLIENT_DECISION_REGISTER.md`](HSE_CHAKAN_CLIENT_DECISION_REGISTER.md). It records confirmed technical facts separately from assumptions and unanswered client questions, and provides response fields for facility structure, actor authority, all six permit types, equipment, SOPs, notifications/KPIs, and historical/audit evidence.

- Each decision has an ID, business area, question, rationale, established choices where applicable, blank client response, implementation dependency and Open status. No unresolved policy is marked approved.
- All six permit templates remain `DEMO ONLY`; operational authorize/activate/resume actions remain blocked.
- Phase 1B local counts are included only as a local snapshot and are explicitly not interpreted as Chakan operational data.
- The register includes proposed client submission headers, technical dependencies, implementation blockers and a Phase 1 completion checklist.
- No application code, database data or schema was changed for Phase 1C.

### Exact files inspected for this gap analysis

- Documentation: `docs/HSE_IMPLEMENTATION_TRACKER.md`.
- Frontend: `frontend/src/routes/hse.tsx`; `frontend/src/components/wms/app-shell.tsx`; `frontend/src/components/hse/hse-workspace.tsx`; `hse-register.tsx`; `hse-analytics.tsx`; `hse-attendance.tsx`; `hse-assigned-actions.tsx`; `frontend/src/lib/hse.ts`; `frontend/src/lib/api-client.ts`.
- HSE backend: `backend/business-service/app/modules/hse/models.py`; `router.py`; `registers.py`; `phase2.py`; `phase3.py`; `reminders.py`; `exports.py`.
- Authorization/notifications and relationships: `backend/business-service/app/security/system_admin_scope.py`; `dependencies.py`; `site_operations.py`; `backend/business-service/app/modules/notification/infrastructure/api/router.py`; `backend/business-service/app/modules/warehouse/infrastructure/persistence/models.py`; `backend/business-service/app/modules/assembly/infrastructure/persistence/models.py`.
- Schema/test evidence: `backend/business-service/alembic/versions/hse_phase1_20261215.py`; `hse_phase1_work_permit_enhancement_20261217.py`; `backend/business-service/tests/test_hse_permits.py`; `test_hse_registers.py`; `frontend/tests/hse-permit-lifecycle.test.tsx`; `frontend/tests/e2e/hse-phase2-local.spec.ts`.

This gap analysis documents current code and the recorded Phase 5 test evidence only. It does not certify Chakan regulatory compliance, completeness of plant assets/SOPs, production email delivery, or live authorized-user behavior.

## Permit board update (18 December 2026)

This section replaces earlier notes that say no nine-hour rule is used, that permit issue is always disabled, and that expired certificates are not notified.

- **Validity:** a permit lasts at most 9 hours and cannot start in the past (5 minutes of grace). The form and the API both enforce this, on save and on submit.
- **Submission:** the API requires an Actioner, contractor, location, zone, area, equipment, PPE, supervisor, requester details, all checklist answers, a site photo and a signature. Drafts may be incomplete.
- **Checklists:** version 2 of all six checklists follows common industry practice and is stored in `app/modules/hse/checklists.py`. The client has not approved the wording.
- **Issue gate:** a permit can be issued only when its checklist version has been approved in HSE Settings by someone in `HSE_TEMPLATE_APPROVER_IDS`. Until then it stays DEMO ONLY. Permits already submitted stay DEMO ONLY after approval.
- **Authority:** `HSE_PERMIT_APPROVER_IDS` fills the Actioner list. `HSE_PERMIT_ISSUER_IDS` may issue, activate and resume. Creators cannot approve or issue their own permits.
- **Notices:** the Actioner is told when a permit is submitted, and the creator when someone else changes its status. Delivery is in-app only.
- **Certificate alerts:** expired certificates now alert. A threshold missed during downtime is sent on the next hourly run.
- **Lists:** Safety Engineers maintain sites, contractors, zones, areas and high risk activities in HSE Settings.
- **Screens:** HSE Settings. The template's Home and Modules screens and phone bottom bar were removed at the owner's request. HSE pages use the shared WareHub theme, at the owner's request, instead of the reference video's purple.
- **Database:** migration `hse_permit_board_20261218`. Its downgrade is refused because it would delete signatures and photos. Restore `backups/ams_business-before-hse-permit-board-20261218.dump` instead.

## Equipment QR labels (18 December 2026)

This section replaces earlier notes on equipment tracking IDs and QR contents.

- **Tracking ID:** new equipment gets `CHK-EQ-<CODE>-<0001>`, numbered per category code, such as `CHK-EQ-LFT-0001`. The ID never changes, even if the category does. Equipment registered earlier keeps its `EQ-` ID.
- **Never reused:** `hse_equipment_counter` holds the last number issued, and `hse_record.number` is unique.
- **Categories:** `hse_equipment_category` holds the name and code. Only a Head Admin can change the list, in HSE Settings. This is the one HSE write a Head Admin has. Once used, a category's name and code are fixed and it can only be deactivated.
- **QR:** holds only the tracking ID. Labels printed earlier, which hold the record ID, still scan.
- **Labels:** 95 x 54 mm, ten to an A4 page, from the details screen or for selected rows. They carry the tracking ID, name, category, plant name and "Scan for current inspection status". Inspection status is never printed.
- **Scanning:** Scan Camera and Upload QR open the equipment record, with the live inspection status first. It shows the worst result among the latest completed inspections of each type.
- **Database:** migrations `hse_equipment_tracking_20261219` and `hse_equipment_categories_20261220`. The second maps free-text categories to the list and keeps the original text in the record. Both refuse a downgrade, which would lose issued numbers and codes.
