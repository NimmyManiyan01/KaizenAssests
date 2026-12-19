# HSE Facility-Level Access Control Impact Assessment

**Status:** design assessment only. No facility isolation is implemented or verified by this document. No application files, models, APIs, or migrations were changed for this assessment.

## Scope and evidence

The current HSE UI is a single `/hse` route with 12 tab/page experiences documented in `docs/HSE_IMPLEMENTATION_TRACKER.md` (Dashboard, Work Permits, Plant Observations, Equipment Master, Third-Party Inspections, Incidents & Accidents, Near Miss Reporting, HSE Training, Toolbox Talks, Safe Working Man-hours, SOP Management, Reports & Analytics). `frontend/src/routes/hse.tsx` selects tabs and renders shared components; most registers share `frontend/src/components/hse/hse-register.tsx`, while permits use `hse-workspace.tsx`, analytics use `hse-analytics.tsx`, and assigned evidence uses `hse-assigned-actions.tsx`.

The backend routers are mounted in `backend/business-service/app/main.py`: permit APIs in `app/modules/hse/router.py`, register/report APIs in `app/modules/hse/phase2.py`. Findings below describe the inspected repository state and are a design basis, not a runtime security verification.

## Existing persistence and relationships

| Model/table | HSE use and relationships | Facility implications |
|---|---|---|
| `PermitTemplate` / `hse_permit_template` (`app/modules/hse/models.py`) | Shared code-keyed checklist and field schema; `WorkPermit.permit_type` references `code`. | A template is currently global. Decide whether templates remain global or need facility-specific versions; do not scope by guessed facility names. |
| `WorkPermit` / `hse_work_permit` | Permit lifecycle, creator ID/name, free-text location fields, JSON checklist responses/supporting files, and one inline attachment. `permit_type` FK to template. `number` is globally unique. | Must be scoped. Permit relationship to equipment/SOP is currently textual/reference-based rather than relational, so linked-resource authorization must be deliberate. |
| `WorkPermitHistory` / `hse_work_permit_history` | Child history row with FK `permit_id` to `WorkPermit`. | Scope through the parent permit for every history/detail query; history must not be fetched by ID alone. |
| `HseRecord` / `hse_record` | Shared polymorphic rows identified by `module`; JSON `data`; optional self-FK `related_id`; `scope_key` currently used for daily hours uniqueness; global unique `number`. | Must be scoped for every module. Related equipment, inspection and SOP revision rows must share a facility or be rejected across facilities. Clarify whether `scope_key` uniqueness becomes facility-aware. |
| `HseAttachment` / `hse_attachment` | Child evidence/SOP/certificate/attendance attachment, FK `record_id` to `HseRecord`. | Scope by an authorized parent query; never authorize by attachment ID or record ID independently. |
| `SystemAuditLogModel` / `system_audit_log` | Generic audit rows; HSE audit entries use `module="HSE"` and target reference (permit/record number), with no HSE foreign key or facility key. Workflow history is reconstructed from these rows. | Historical audit visibility must resolve target to scoped entity, or gain durable facility context. Existing target-reference-only rows cannot always be assigned safely. |
| `NotificationModel` / `notification` | Existing general notification table; HSE scheduler writes role-scoped notifications with target in message/link/idempotency key; no user or facility FK. | Role-scoped HSE reminders can disclose cross-facility record numbers and schedules. Recipient and facility policy plus dedupe semantics must be decided and represented. |

`WorkPermitHistory.permit_id`, `HseAttachment.record_id`, `HseRecord.related_id`, and `WorkPermit.permit_type` are the explicit HSE model relationships. Equipment inspections link with `HseRecord.related_id`; SOP revisions point to a root SOP through `related_id`. Permit equipment and SOP references are currently text / resolved references, not enforced foreign keys.

## Facility-like text and identity sources

- `WorkPermit.location` (required), `plant`, `area`, `zone`, and `work_location` (optional) in `models.py` and `PermitInput` (`router.py`). `project_reference` is also text.
- `HseRecord.location` in `models.py`; module-specific `plant`, `area`, `company`, category and other dimensions are stored in JSON `data` and validated by `registers.py`.
- Reports and register filters use case-insensitive free-text matching for location; `plant` and `area` are exact string comparisons against JSON values (`phase2.py`). These are filtering fields, not authorization boundaries.
- `WarehouseModel` (`warehouse_configuration`) is a singleton warehouse configuration (`app/modules/warehouse/infrastructure/persistence/models.py`); `UserAccountModel.warehouse_ref_id` is not a demonstrated multi-facility HSE assignment.
- `AssemblyProjectModel`, `AssemblyUnitModel`, and `SiteEngineerUnitAssignmentModel` represent assembly/site-engineer scope, not an approved HSE facility hierarchy or Safety Engineer assignment.
- No facility master or HSE facility assignment model was found. Do not infer a facility from free-text strings or reuse warehouse/assembly identity without an approved mapping decision.

## Current authorization flow

1. `get_current_user` in `app/security/dependencies.py` resolves persisted staff sessions and canonical role/permission claims. Safety Engineer sessions are restricted to HSE paths; Head Admin sessions are separately constrained to permitted admin/HSE paths. `CurrentUser` includes role, permissions, session and staff account identity but no HSE facility assignments.
2. Permit and register shared `_read` requires a persisted staff/session identity and exact role `SAFETY_ENGINEER` or `HEAD_ADMIN`; `_write` permits only `SAFETY_ENGINEER`. Permit actions add creator checks and explicit `hse:permit:approve` / `hse:permit:issue` permission checks, with issuance independently blocked for demo-only permits (`router.py`). SOP action permissions are in `phase3.py`.
3. Read authorization is currently module/role visibility, not row/facility scope. Several direct loads (`_permit`, `read_record`) fetch by UUID and then apply selected SOP/incident/attendance restrictions. List, detail, report and file paths therefore need a common facility guard at query and object level.
4. Assigned corrective-action APIs use a separate staff session path and `_assignee_id` ownership (`phase2.py`). This is object assignment control but not facility control. Assignment must not accidentally grant broader facility reads.
5. Frontend role guards, page permissions and hidden controls (`frontend/src/routes/hse.tsx`, `frontend/src/lib/auth-utils.ts`, `frontend/src/components/wms/app-shell.tsx`) are navigation/UI controls and cannot enforce data isolation.

## Endpoint and page dependency inventory

All endpoints below are under `/api/v1/hse`. Calls are made through `frontend/src/lib/api-client.ts` by the listed UI components.

| Page/experience | API dependencies | Data requiring facility scope |
|---|---|---|
| Dashboard | `GET /reports` (metrics, trends, attention, reminders, optional snapshot) | All records and permits feeding aggregates; reminders; drill-down source rows. |
| Work Permits | `GET /templates`, `GET/POST /permits`, `GET/PATCH /permits/{id}`, `GET /permits/{id}/attachment`, `POST /permits/{id}/transition` | Permit rows, counts, detail, inline attachment, transition, history, and any resolved equipment/SOP. Templates only if approved to vary by facility. |
| Plant Observations | `GET/POST /registers/observations`, `GET/PATCH /records/{id}`, `POST /records/{id}/transition`, `GET /records/{id}/files/{file_id}` | Observation and linked attachments/audit history; assigned evidence relationship. |
| Equipment Master | `GET/POST /registers/equipment`, record detail/edit/transition, `GET /equipment-qr?payload=…`, file endpoint | Equipment, QR lookup, related inspection history/certifications, attachments. |
| Third-Party Inspections | `GET/POST /registers/inspections`, record detail/edit/transition, file endpoint | Inspection and linked equipment must be same authorized facility; certificate files and latest-certification calculations. |
| Incidents & Accidents | `GET/POST /registers/incidents`, record detail/edit/transition, file endpoint | Incident data, sensitive fields, files, counts and audit history. Existing Head Admin redaction is a separate policy dimension. |
| Near Miss Reporting | `GET/POST /registers/near-misses`, record detail/edit/transition, file endpoint | Near-miss rows/evidence/history and report counts. |
| HSE Training | `GET/POST /registers/training`, record detail/edit, attendance export, attendance employees/history, file endpoint | Session and participant identity/history/export/certificates. `GET /attendance/employees` is employee master search, not a facility-filtered HSE record; define necessity and allowed staff directory scope. |
| Toolbox Talks | `GET/POST /registers/toolbox`, record detail/edit, attendance export, attendance employees/history, file endpoint | Session, participant history, exported attendance and attachments. |
| Safe Working Man-hours | `GET/POST /registers/hours`, record detail/edit, `/reports` | Hours rows and overlap/uniqueness rules; ensure same date in different facilities is not treated as conflicting if policy says independent. |
| SOP Management | `GET/POST /registers/sops`, record detail/edit/transition, file endpoint | SOP and all revisions/files; published references returned in permit context; global vs facility controlled-document visibility is a policy decision. |
| Reports & Analytics | `GET /reports` with filters, pagination and `export=true&format=csv|pdf|xlsx` | Every source query, derived KPI, attention and closure event, recent item, snapshot, and output file must apply the same scope before aggregation/export. |
| Assigned HSE Actions (auxiliary HSE experience, in addition to the 12 pages listed in the tracker) | `GET /assigned-actions`, `POST /assigned-actions/{record_id}/evidence` | Assigned action must belong to an allowed facility and current assignee; evidence uploads and subsequent record detail remain separately scoped. |

Other backend HSE endpoints: `GET /records/{id}/attendance.xlsx`; `GET /attendance/history`; `GET /attendance/employees`; `GET /equipment-qr`; `GET /templates`; `GET /registers`. Every endpoint must be classified read/write, protected or reference data. Do not let a convenience endpoint bypass facility filtering.

## Entities that require facility-level scoping

**Directly scoped:** `WorkPermit`, `HseRecord` across every module (permits are separate), list and aggregate queries, and any facility-specific `PermitTemplate` if approved.

**Inherited through parent:** `WorkPermitHistory`, `HseAttachment`, audit history, permit file bytes, attendance export/history, SOP revision chains, equipment inspection/certification history, QR lookup results, permit-linked resources, and corrective-action evidence. An inherited child must only be loadable after confirming its parent is in scope.

**Derived or side-channel data:** report totals/trends/snapshots, pagination totals, status counts/KPIs, attention lists, exports, recent rows, audit-derived closure metrics, reminder messages/links, employee participant history and notification feed. Scope before aggregation and before producing any record reference.

**Actor/assignment data:** Safety Engineer facility grants; any facility-bound reviewer/publisher/approver grants; assigned staff action-to-facility consistency. Existing `UserAccountModel` roles, `applications`, `page_permissions`, and explicit permissions do not currently express HSE facility membership.

## Proposed authorization flow (policy-neutral)

1. Authenticate persisted session as today. Resolve current, active HSE facility assignments from an approved authorization source on the backend; do not trust a facility ID supplied by the browser or JWT unless it is validated against current assignments.
2. Resolve an explicit operation policy (read, create, edit, transition action, review/publish, file download, report/export) and actor-specific grants. Role permissions remain necessary but do not imply facility access. Define Head Admin monitoring scope, Safety Engineer assignment behavior, and assigned staff evidence behavior before implementation.
3. Build a reusable facility scope predicate and apply it in SQL to base queries before filtering, sorting, counts, pagination, aggregation, locks, or fetching attachment bytes. Create/update must validate facility assignment and all related objects. A client-supplied facility may select among authorized facilities but can never grant access.
4. For object IDs, query by both object ID and authorized facility predicate; return the existing non-disclosing not-found response for out-of-scope objects. Apply the same predicate before transition locks and writes to prevent IDOR and race gaps.
5. Scope child and related data through the parent and reject cross-facility `related_id` links. Apply same-scope checks to report and export sources, audit-derived joins, QR, downloads, and reminders. Explicit global/shared records require a separately approved visibility rule.
6. Record actor, facility, object and result in audit context where permitted; preserve historical provenance and do not retrofit facility values from ambiguous text.

## Changes required (future implementation)

### Database and migration

- Obtain a client-approved canonical facility identity/master and source mapping first. Names, IDs, hierarchy (facility/site/plant/area), lifecycle, shared records, and whether records can move are unspecified; no values are proposed here.
- Add facility identity and user-to-facility assignments (or a clearly approved equivalent), including active dates/status and an index/uniqueness policy. Decide how permission grants for review/publish/approval bind to facility and how they are revoked.
- Add nullable facility references to `HseRecord` and `WorkPermit`, with indexes and suitable constraints. Add facility-aware uniqueness: current globally unique HSE/permit numbers may stay globally unique; `HseRecord.scope_key` and hours overlap semantics need explicit review. Preserve existing IDs and child FKs.
- Consider direct facility ID in audit rows and notifications for durable attribution. If not added, ensure audit/notification visibility can be resolved safely and efficiently through scoped target records. Generic audit rows and role-scoped notifications currently lack facility attribution.
- Define facility behavior for templates, SOP library, issued/historical record retention, and object moves. A parent-only scope can support attachment/history inheritance without duplicating facility columns, but foreign-key and ORM query design should make inheritance explicit.
- Prefer additive, staged migration; backfill only rows with an authoritative mapping. Leave ambiguous historical HSE data explicitly unmapped and inaccessible to facility-scoped users until a client-approved compatibility policy says otherwise. Do not match plant/location strings heuristically.

### API and service

- Add server-side facility assignment resolution and reusable scoped repository/query helpers. Avoid a mix of protected and unprotected `select(HseRecord)` / `select(WorkPermit)` paths.
- Add or accept a facility selector on list/create/report APIs only after policy is decided; validate selector against current grants. Preserve existing callers during rollout with an explicit compatibility mode and defined behavior for unmapped records; do not silently interpret missing facility as all facilities.
- Scope object fetches, attachment downloads, attendance exports/history, QR, relational parent/child traversal, transitions, report closure audit queries, and scheduler generation. Enforce on writes as well as reads.
- Check related equipment, SOP revisions, permit template, and parent records belong to the same scope or are explicitly global. Prevent arbitrary `related_id` cross-facility linking.
- Define non-disclosing 404/403 behavior and audit denied cross-facility attempts without putting sensitive target data into messages.
- Add facility context to scheduler targeting/deduplication and notification delivery. Decide whether notifications are per assigned user, per facility role, or another recipient model; role-only rows are insufficient for isolation.
- Keep existing sensitive-incident and SOP visibility restrictions as additional conditions intersected with facility access.

### Frontend

- Carry selected authorized facility context through the HSE workspace, forms, filters, deep links, dashboard and exports, based on API-returned authorized choices. Do not treat the selector, hidden navigation, or cached client state as authorization.
- Display facility context in record details and, where appropriate, add facility selection/filter to all 12 experiences. Handle unmapped historical rows explicitly according to approved policy.
- Send facility selectors only as request context; server derives/validates access. Clear or refresh cached data on facility/session changes and prevent stale cross-facility detail panels or download links.
- Update API types and tests for facility IDs only after actual identifier contract and API compatibility strategy are agreed.

## Migration and compatibility risks

- Existing rows have no facility key. `location`, `plant`, `area`, `zone`, and `work_location` are free-text, inconsistently optional and not normalized. Automated backfill can misclassify, collide, or leak records. Unmapped policy is a release blocker.
- Existing old HSE records and permits must remain readable according to an explicitly approved legacy policy; facilityless records must not accidentally be global. Historical audit logs are target-reference-only; notifications are role-scoped and link by module/tab. They cannot be safely assigned to a facility by their present schema alone.
- Adding non-null keys immediately would fail for existing rows; nullable staged rollout/backfill/constraint sequencing is needed. Unique global record numbers can remain stable; changing key semantics can affect downstream links/tests.
- `scope_key` on hours is globally unique and embeds a hash of text place/plant/area/company. Facility-specific uniqueness should avoid false conflicts across facilities while preserving existing duplicate protection; advisory locking currently locks only by day.
- `HseRecord.related_id` supports equipment inspections and SOP revision chains. Partial or invalid backfills can create cross-scope edges; validate complete chains and prevent mixed facility associations.
- Template catalog is shared and permit templates are seeded by migration; adding facility variants affects permit creation, historical template snapshots and client-defined versions.
- Notification idempotency keys currently include record/due date/role. Adding facility or recipient semantics must avoid duplicates, orphaned reminders, and old reminders leaking post-cutover.
- Migration downgrade policy for HSE data is intentionally conservative in `hse_phase2_records.py` (downgrade raises); plan backup, expand/contract rollout and forward-fix recovery, not destructive downgrade.
- Reporting must scope at source query before metrics. Filtering returned rows after KPI/count/limit generation leaks counts, page lengths and trends even if UI rows are filtered.

## Security test scenarios

Create synthetic facilities A/B from approved test fixtures only; no production names/IDs. Use separate assigned Safety Engineer accounts, Head Admin according to approved policy, an unassigned user, and an assigned corrective-action staff user.

1. List/search/count/pagination: A caller receives only A rows and A totals; B records do not affect counts, trends, filters, search, recent rows, attention, or page boundaries.
2. IDOR: request B permit/record detail, edit, transition, history, QR payload, attendance workbook, file ID, attachment ID and related-resource ID using A credentials. Verify non-disclosure and no state change.
3. Write forgery: create/update record with B facility ID, move A row to B, reference B equipment/SOP, or upload to a B parent. Reject without partial writes; test concurrent update/transition locking.
4. Roles and permissions: A Safety Engineer without approval grant cannot approve even in A; A approver cannot approve B; creator self-approval remains denied. Test SOP review/publication grant by facility and Head Admin read-only/facility policy. Preserve demo issue denial.
5. Reports/exports: test every module and general reports in CSV/PDF/XLSX; date/location/plant/area/category/company/status/attention filters, offset, snapshot, current vs period metrics and audit closure counts must exclude B before aggregate/export generation.
6. Files and participant privacy: cross-facility SOP, incident, inspection certificate, attendance, observation evidence, permit attachment and corrective-action evidence URLs; ensure protected incidents and attendance remain restricted even within an otherwise authorized facility.
7. Relationships and derived metrics: equipment history, latest inspection selection, SOP revision chain, permit-linked equipment/SOP, hours duplicate/overlap rule and attendance history cannot join/count records across facilities.
8. Notifications and scheduler: seed B expiring/overdue rows; run scheduler as deployed. A recipient/feed/dashboard must not learn B number, due date or link. Verify approved recipient targeting, facility-aware idempotency, retries and stale pre-migration notification behavior.
9. Legacy/unmapped: confirm unmapped old rows are neither implicitly global nor assigned via fuzzy text match; verify approved administrative remediation path, audit trail and unchanged original history.
10. Authorization lifecycle: grant, revoke, deactivate and expire facility assignments while sessions/caches remain active; check enforcement reflects server-side policy promptly.
11. Direct backend coverage: exercise each endpoint without the frontend and assert scope predicate is applied to both reads and writes. Include test-header auth only in its allowed test configuration; it must not be treated as production facility proof.

## Dependencies and recommended implementation order

1. **Policy and master data:** approve facility definition/source, hierarchy and identifiers; mapping to any existing organizational records; actor scope (Safety Engineer, Head Admin, assigned staff); shared template/SOP visibility; record transfer, historical/unmapped policy; notification recipients; and facility-bound approval grants.
2. **Data inventory and design:** count/classify existing permits and records by module, profile text-field quality and related chains, quantify unmapped audit/notifications, define canonical constraints/indexes, and document rollback/forward-recovery and compatibility behavior. No heuristic backfill.
3. **Authorization/data layer:** implement assignment resolution and one reusable SQL scope policy; add facility-aware repository methods and relationship checks. Add focused backend tests before migrating production data.
4. **Schema and staged backfill:** additive master/assignment and nullable HSE references; deploy dual-read/write only with explicit unmapped behavior; backfill only authoritative mappings; reconcile counts/relationships; then apply approved constraints/indexes. Keep auditability and stable record IDs.
5. **Endpoint coverage:** permit and register CRUD/list/detail/transition; child files/history/attendance/QR; related traversal; then reports, exports, dashboards, notifications and scheduler. Audit all raw queries for scope before count/aggregate/limit.
6. **Frontend context:** authorized facility selector/context, filters/forms/deep links/cache invalidation and clear unmapped state. Keep all enforcement server-side.
7. **Security acceptance:** run cross-facility matrix against every endpoint, role and download/export path; test legacy rows, revocation and metrics; obtain client sign-off for policy and data reconciliation.
8. **Rollout:** staged deployment, monitor denied/unmapped access and leakage indicators, reconcile notification behavior, then enforce final non-null/constraints only if the approved policy supports complete mapping. Keep operational permit issuance separately blocked unless its safety approvals are independently satisfied.

## Explicit unknowns

This assessment does not select facility names, identifiers, hierarchy, data source, Safety Engineer assignment rules, Head Admin monitoring policy, shared-data behavior, retention rules, unmapped-record visibility, or notification recipient rules. Each is a required input to final schema and authorization design. The current role checks, location filters, sidebar state, and existing tests do not establish facility isolation.
