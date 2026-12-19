# Chakan HSE Client Decision Register and Data Readiness

**Purpose:** collect client decisions and source data required to complete facility policy and make a facility-level implementation plan actionable.  
**Status:** draft for client response. No decision below is approved until the client records an explicit answer and approver. No implementation changes were made for this phase. Operational permit actions remain blocked.

## 1. Executive summary

Phase 1A found no canonical facility master or HSE facility assignment model and identified role-wide HSE reads, free-text location fields, and facilityless audit/notification structures. Phase 1B inspected only the verified local development database: it had zero WorkPermit and HseRecord rows, six templates, 48 HSE audit rows whose targets did not match current HSE record numbers, and zero HSE-typed notifications. These local counts do not establish that Chakan has no operational data and cannot substitute for an authoritative Chakan inventory.

The client must decide the facility hierarchy and stable identifiers, user and approval scope, the operational policy for all six permit types, complete equipment and SOP sources, notification recipients, KPI definitions, and treatment of historical/unmapped records. Permit templates are still marked `DEMO ONLY`; authorization to issue, activate, or resume remains explicitly denied. Nothing in this register removes that safeguard.

**Response instructions:** for every decision, record the selected answer or “no decision,” supporting source/document, client owner/approver, and date. “Open” means not approved. Blank response cells are intentional.

## 2. Confirmed technical facts

- The HSE workspace has 12 pages/experiences documented by the tracker. HSE operational data use `WorkPermit` and a shared polymorphic `HseRecord` table; attachments, permit history, audit, and notifications use their existing child/shared structures.
- Current schema has no canonical HSE facility table, facility FK on HSE business rows, or user-to-facility assignment. `location`, `plant`, `area`, `zone`, and `work_location` fields are free text and cannot be treated as authorization keys.
- Safety Engineer has HSE read/write at the role level; Head Admin has read-only monitoring with separate existing restrictions for sensitive incident and attendance data. These current roles do not define facility access.
- Permit review/approval checks include creator separation and explicit permission checks. Operational authorize/activate/resume actions are blocked for all current demo templates. Existing `hse:permit:approve` and `hse:permit:issue` permission checks do not constitute approved facility-bound provisioning.
- Six template codes/names in `hse_phase1_20261215.py`: `COLD_WORK` (Cold Work Permit), `WORK_AT_HEIGHT` (Work at Height Permit), `HOT_WORK` (Hot Work Permit), `LIFTING` (Lifting Work Permit), `LOTO` (Energy Isolation / LOTO Permit), and `ENERGIZED_ELECTRICAL` (Energized Electrical Work Permit). Their current checklists and form fields are examples marked demo-only, not client-approved safety rules.
- HSE Equipment Master and inspections use HSE records; inspection-to-equipment links use `HseRecord.related_id`. Permit associated equipment is free text. SOP revisions use `related_id`; SOP files and evidence are HSE attachments. Attendance is stored in HSE record JSON.
- Existing reminder jobs create role-scoped in-app certificate-expiry and overdue-corrective-action notices. Expired certificates appear in attention/report logic, but the scheduler does not currently send an expired-certificate notification. Permit approval notices and SOP review reminder policy are not established. Email/external notification delivery is not implemented/verified.
- Current dashboard/report data are persisted-data queries, but no client-approved compliance formula or complete Chakan KPI definitions are specified. Incident-free hours are currently unavailable pending policy.
- Phase 1B local snapshot: 0 permits; 0 HSE records across observations, equipment, inspections, incidents, near-misses, training, toolbox, hours and SOPs; 0 attachments; 0 permit histories; 6 permit templates; 48 HSE audit rows; 0 HSE notifications. The local database is not Chakan production evidence.

## 3. Assumptions and unanswered questions

### Assumptions for this register only

- “Chakan” identifies the client/site context for requirements gathering; it does not establish the number of facilities, the facility boundary, or a master-data identifier.
- The six existing permit type names are the current product catalog; names do not define permit applicability, prerequisites, safe work methods, or authority.
- A client may answer “not applicable” or propose another choice. No current choice is presumed approved.

### Unanswered

All DEC items below are open. No client policy, selected facility IDs/names, per-type safety prerequisite, recipient list, compliance formula, or historical record mapping has been supplied in the inspected materials.

## 4. Outstanding client decisions

For every row, the **Client response** column is intentionally blank and **Status** is Open.

### Facility structure and records

| Decision ID | Business area | Question | Why it matters | Available choices, if established | Client response | Implementation dependency | Status |
|---|---|---|---|---|---|---|---|
| FAC-01 | Facility structure | How many authorization-boundary facilities are in scope for the Chakan rollout? | Defines master rows, data partition and acceptance scenarios. | No approved choice established. |  | Facility master and migration inventory. | Open |
| FAC-02 | Facility structure | What are each facility's official display name, stable immutable ID, code, status and effective dates? Provide authoritative source/owner. | Prevents name-based identity and supports renames/retention. | No identifiers established. |  | Facility master and external reference contract. | Open |
| FAC-03 | Facility structure | What is the approved hierarchy and relationship among facility, plant, site, area, zone and work location? Which levels are access boundaries versus descriptive sublocations? | Clarifies whether one facility contains multiple plants/areas and prevents broad/narrow scope errors. | No hierarchy established. |  | Facility schema, selectors, reporting and authorization predicates. | Open |
| FAC-04 | Facility structure | Can a Safety Engineer be assigned to multiple facilities? Can assignments be temporary or time-bound? | Determines assignment cardinality and access lifecycle. | No rule established. |  | User-facility assignment model and session-time enforcement. | Open |
| FAC-05 | Facility structure | Does Head Admin have global HSE visibility, assigned-facility visibility, or another reviewed scope? Do existing incident/attendance restrictions remain? | Defines a high-privilege read boundary and intersects current privacy restrictions. | Global, assigned, or client-defined alternative are questions, not approved options. |  | Head Admin policy and tests across every read/export path. | Open |
| FAC-06 | Facility structure | May an HSE record or permit be transferred between facilities? Who may request/approve it, when, and how are history, files and prior approvals retained? | A reassignment can alter who sees sensitive history and audit. | No transfer policy established. |  | Move authorization, audit provenance, relationship validation, migration behavior. | Open |
| FAC-07 | Facility structure | Are any records, template versions, equipment, SOPs or reports intentionally shared across facilities? How is shared scope represented and who can publish it? | A global/shared exception must be explicit and cannot be inferred from missing facility ID. | No sharing policy established. |  | Data model, query policy, UX labels and security tests. | Open |
| FAC-08 | Facility structure | What should users see for legacy records that remain unmapped after approved reconciliation? Who can resolve them and what evidence is required? | Prevents facilityless records becoming implicitly global or silently disappearing. | No unmapped-data policy established. |  | Backfill, read policy, remediation workflow and go-live criteria. | Open |

### User access and authorization

| Decision ID | Business area | Question | Why it matters | Available choices, if established | Client response | Implementation dependency | Status |
|---|---|---|---|---|---|---|---|
| AUTH-01 | Safety Engineer assignment | Which named staff accounts may access HSE, and which facility IDs is each assigned to? What source owns provisioning? | Existing role has no facility assignments. | No assignment list or source established. |  | User-facility mapping and onboarding workflow. | Open |
| AUTH-02 | Permit creator | Which roles/users can create and own a permit in an assigned facility? Can contractors request permits, and through what controlled identity? | Current creator ownership is tied to a staff account; it does not define facility request authority. | No approved creator policy established. |  | Create authorization, identity and creator audit fields. | Open |
| AUTH-03 | Permit reviewer | Which named people/roles review each permit type and facility? Must review be independent of creator? | Current review flow and facility authority must align with approved responsibility. | Current code requires a different Safety Engineer for certain review actions; client must confirm operational rule. |  | Facility-bound review grant and transition tests. | Open |
| AUTH-04 | Permit approver | Who approves each permit type/facility, and can a reviewer also approve? Must approver be independent of creator, reviewer, or both? | Prevents self-approval and defines separation of duties. | Current code prevents creator self-approval and checks explicit approval permission; whether reviewer/approver must differ is not fully established. |  | Permission provisioning, audit records, workflow constraints. | Open |
| AUTH-05 | Permit issuer | Which named competent/authorized person can issue each permit type at each facility? What authority/license evidence is required and how is it kept current? | Issue is operationally blocked and has no named issuer mapping. | No issuer list/credential policy established. |  | Facility-bound issue authorization; keep blocked until policy and safeguards approved. | Open |
| AUTH-06 | SOP reviewer/publisher | Who owns, reviews, approves and publishes SOPs for each applicability scope? Must publisher differ from submitter/reviewer/approver? | Existing explicit SOP review/publish grants lack approved provisioning and current separation is incomplete. | No roster or independence policy established. |  | SOP grants, transition policy and revision audit. | Open |
| AUTH-07 | Corrective-action assignee | Which staff/contractor identities may be assigned, acknowledge work, upload evidence, and see instructions? Are cross-facility assignments allowed? | Current assignment uses active staff account reference but is not facility-bound. | No cross-facility/contractor policy established. |  | Assignment picker, backend object scope and evidence access. | Open |
| AUTH-08 | Head Admin | What may Head Admin read, export, download, search or monitor across facilities? Which existing incident and participant-data restrictions must remain? | Role-wide monitoring today is not a facility decision; exports can expose data. | No scope approved. |  | Read-only facility policy applied to lists, details, files, reports and exports. | Open |
| AUTH-09 | Independent approval | Which transitions require independent second-person review/approval? Is one independent reviewer sufficient or are separate review and approval actors required by type? | Code currently applies some independence checks but not a complete client-approved authority matrix. | No per-transition matrix established. |  | Workflow state machine, role grants and acceptance tests. | Open |
| AUTH-10 | Deactivation/revocation | How are facility assignment, role, approval grant and issuer authority revoked on transfer, leave, termination, credential expiry or account disablement? What is effective immediately? | Stale sessions or grants may retain access or authority. | No revocation SLA or lifecycle defined. |  | Server-side assignment refresh, session/cache policy and audit. | Open |
| AUTH-11 | Delegation/absence | Is delegation permitted for permit/SOP actions? Who may delegate, for what dates/facilities/types, and how is it audited? | Prevents informal credential sharing and ambiguous approval provenance. | No delegation policy established. |  | Grant schema, effective-time checks and audit evidence. | Open |

### Six permit-type policy register

**Confirmed product fact:** the six codes/names below exist, and their templates are marked `DEMO ONLY`. Their current checklist questions/fields are provisional examples. All actual safety controls, prerequisites and authority are client decisions. For every permit type, the client must supply a completed type-specific policy row covering all columns; “use the existing template” is not an approval.

| Decision ID | Existing type and demonstrated example fields only | Decisions required: purpose / scope / prerequisites / documents | Decisions required: review / approvals / authorized issuer | Decisions required: activation / suspension / resume / closure | Client response | Implementation dependency | Status |
|---|---|---|---|---|---|---|---|
| PERM-01 | `COLD_WORK` — Cold Work Permit; example field: tools/equipment. | Define what work requires this permit, boundaries/exclusions, prerequisite assessments/authorizations, mandatory evidence/documents, validity window and work location data. | Name reviewer(s), approver(s), independence rules and authorized issuer for each applicable facility; define required competencies/credentials. | Define who confirms start/activation and required checks; suspension triggers/authority; resume checks/reauthorization; completion evidence, closeout and retention. |  | Signed type-specific policy, template version and backend validators; operational actions remain blocked until accepted. | Open |
| PERM-02 | `WORK_AT_HEIGHT` — Work at Height Permit; example fields: access/fall-protection equipment and rescue-plan reference. | Define applicability, scope/exclusions, prerequisite assessment/authorizations, required equipment/competency evidence, rescue documentation and validity. Client defines all thresholds and controls. | Name review/approval authorities and competent issuer; define independence, substitutions and credential evidence. | Define activation verification; suspension conditions; required reassessment before resumption; completion/return of equipment/closeout records. |  | Approved type requirements and equipment/training linkage, with per-facility grants. | Open |
| PERM-03 | `HOT_WORK` — Hot Work Permit; example fields: fire watch and fire controls. | Define covered work and boundary; prerequisite risk review/other permits; required evidence, monitoring/clearance documents and validity. No specific control is presumed. | Identify required reviewers/approvers and authorized issuer by facility/type; specify competency and independent checks. | Define start authorization and on-site activation checks; suspension triggers; revalidation to resume; post-work checks and closeout evidence/retention. |  | Client-approved requirements, validations and notification workflow; operational actions remain blocked. | Open |
| PERM-04 | `LIFTING` — Lifting Work Permit; example fields: lifting equipment and personnel/roles. | Define covered lifts, thresholds/exclusions, prerequisite plan/assessment, equipment/inspection/certificate and personnel documentation. Client supplies all thresholds. | Identify review/approval roles and authorized issuer; define required competence, separation of duties and alternate authorities. | Define pre-start/activation confirmation; stop/suspension triggers; changes requiring new review before resume; completion evidence and closeout. |  | Approved lift policy and per-equipment inspection/competency relationships. | Open |
| PERM-05 | `LOTO` — Energy Isolation / LOTO Permit; example fields: isolation references and zero-energy verification. | Define scope, energy-source identification requirements, required isolation/verification documents, prerequisite assessment and validity. All procedures must come from client policy. | Identify isolation authority, independent checker, reviewer/approver and issuer per facility; define credentials and role separation. | Define activation/verification authority; suspension and handover rules; safe re-verification/authorization for resume; restoration, closure and evidence retention. |  | Approved client isolation lifecycle and auditable checks; no inferred procedure. | Open |
| PERM-06 | `ENERGIZED_ELECTRICAL` — Energized Electrical Work Permit; example fields: qualified personnel and circuit information. | Define whether/when this permit is applicable, authorization basis, exclusions, prerequisite assessments, competency/evidence, circuit/document requirements and validity. | Name qualified reviewer/approver/issuer and required authority/credential evidence; define independent authorization. | Define activation checks, suspension triggers, reauthorization and resume checks, completion/closeout and retention. |  | Approved exceptional-work policy, qualifications model and per-facility authority. Operational actions remain blocked. | Open |

### Equipment, SOP, notifications and dashboard

| Decision ID | Business area | Question | Why it matters | Available choices, if established | Client response | Implementation dependency | Status |
|---|---|---|---|---|---|---|---|
| EQ-01 | Equipment inventory | What is the authoritative source and accountable owner for the complete Chakan equipment/machinery inventory? Is HSE Equipment Master authoritative or a synchronized subset of another asset master? | Current register is manually maintained and completeness is unproven. | No source/ownership decision established. |  | Import/reconciliation contract and record stewardship. | Open |
| EQ-02 | Equipment fields | For each asset, provide stable client equipment ID, name, category/type, facility and area, manufacturer, model, serial number, status and effective dates. Which fields are mandatory/unique? | Defines reliable asset matching and data quality. | Proposed submission fields; mandatory/unique policy not established. |  | Data schema, dedupe rules and import validation. | Open |
| EQ-03 | Inspections/certificates | Per equipment ID and inspection type, what inspection is required, interval, authorized agency/person, certificate number/document, issue/valid-from/expiry dates, acceptance criteria and notification thresholds? | Current app records expiry but has no approved required-inspection matrix. | No intervals or criteria established. |  | Certification master, validators, dashboard/reminders and permit prerequisites. | Open |
| EQ-04 | QR/barcode | Should client equipment ID become the QR/barcode payload, or should current generated HSE tracking ID remain and map to client ID? What label standard and duplicate/retired-ID rules apply? | Current QR identity is an HSE-generated record number, separate from an external asset source. | No identity choice established. |  | Identifier reconciliation, QR generation/scan and label acceptance. | Open |
| EQ-05 | Equipment reconciliation | What constitutes a match to existing Equipment Master: exact client ID, approved alias/crosswalk, serial number, or manual review? Who approves conflicts and retired duplicates? | Prevents duplicate assets and false matches. | No matching hierarchy established. |  | Controlled import, exception queue and audit trail. | Open |
| SOP-01 | SOP corpus | What source is the complete controlled Chakan SOP repository, and who attests to corpus completeness? | Existing application/repository may be incomplete; tests use fixture documents. | No completeness source established. |  | Inventory baseline and document migration sign-off. | Open |
| SOP-02 | SOP metadata | For every SOP revision, provide document/file, stable SOP ID, revision number, effective date, review date, owner, reviewer, approver, facility/area applicability, status, and superseded revision/reference. | Enables revision continuity, due review and applicable-document resolution. | Proposed required submission fields; requiredness and ID format not approved. |  | SOP import schema, revision-chain validation and access scope. | Open |
| SOP-03 | SOP authority and lifecycle | Who may submit, review, approve, publish, supersede, withdraw/archive, and change applicability? Define independent roles and review cadence. | Current technical transitions do not establish Chakan governance or full role separation. | No lifecycle authority matrix established. |  | Facility-bound SOP grant provisioning and workflow controls. | Open |
| SOP-04 | SOP file and retention | What formats, document classification, retention, archival, and access rules apply to current and superseded files? | File access and retention must follow controlled-document policy. | No retention/access policy established. |  | Attachment migration, file authorization and retention design. | Open |
| NOT-01 | Certificate notifications | Which events should notify: configurable upcoming windows, due-today, expired, failed, missing certificate, or other? What thresholds and quiet periods apply? | Current scheduler sends selected upcoming reminders; it does not send expired notices. | No threshold or event set approved. |  | Scheduler rules, idempotency and test cases. | Open |
| NOT-02 | Corrective actions | When is an action overdue, which state/date rules apply, and what reminders/escalations/repeat interval are required? | Current reminder logic uses target date and non-closed status; client escalation policy is unknown. | Existing technical trigger is known; policy confirmation pending. |  | Reminder query, status transitions and escalation logic. | Open |
| NOT-03 | Permit notifications | Which lifecycle events notify creator, reviewer, approver, issuer, assignee or other users? Include response deadlines, reminder cadence and escalation. | Permit lifecycle notices are not implemented and recipient policy is undefined. | No event/recipient matrix established. |  | Facility-bound recipient resolution and notification channels. | Open |
| NOT-04 | SOP review reminders | What events, lead times, recipients, escalation and overdue handling apply to SOP review? | Review date exists in SOP data, but recipient and reminder policy are not settled. | No policy established. |  | Scheduler, roles and SOP applicability scope. | Open |
| NOT-05 | Recipients/channels | Identify named users or approved role groups per facility/event; specify in-app, email, other channel, backup recipients, escalation, acknowledgement and delivery failure handling. | Existing notification table is role-based and has no individual recipient/facility ID; email delivery is not verified. | No recipient/channel policy established. |  | Recipient model, channel implementation, consent/security and operational support. | Open |
| KPI-01 | Compliance | What exact compliance formula(s) should be reported? Define numerator, denominator, exclusions, evidence, time basis and accountable approver. | Current status metrics are not a client-approved compliance assessment. | No formula established; do not infer a percentage. |  | Metric specification, data quality and sign-off. | Open |
| KPI-02 | KPI definitions | Define each KPI: incidents/classifications, near misses, open/overdue actions, inspection validity, training attendance/completion, Toolbox Talk participation, man-hours, permit states and SOP review currency. | Prevents different reports interpreting the same status differently. | No full KPI glossary established. |  | Data dictionary, aggregation logic and reconciliation tests. | Open |
| KPI-03 | Reporting periods | Which timezone, calendar/fiscal period, start/end inclusivity, facility roll-up, filters, current snapshot vs selected-period semantics and export rounding apply? | Changes dashboard totals and auditability. | Current implementation uses business-time helpers; client reporting period policy is open. |  | API/report contract and dashboard acceptance examples. | Open |
| KPI-04 | Incident-free hours | Which event classes reset the clock, what facility scope applies, how are historical incidents/man-hours treated, and what start date/source is authoritative? | Tracker marks incident-free hours unavailable pending rules. | No definition established. |  | Historical inputs, formula and client validation. | Open |

### Historical data and audit

| Decision ID | Business area | Question | Why it matters | Available choices, if established | Client response | Implementation dependency | Status |
|---|---|---|---|---|---|---|---|
| HIST-01 | Historical records | Which authoritative Chakan source systems/exports contain current and closed permits, observations, equipment, inspections, incidents, near misses, training, Toolbox Talks, man-hours and SOPs? Provide owner, date range and extraction timestamp. | Local Phase 1B data is empty and cannot stand in for operational history. | No source inventory established. |  | Approved non-production/source inventory and migration scope. | Open |
| HIST-02 | Facility mapping evidence | For each historical record, what authoritative facility ID/source field/document establishes facility? Who adjudicates missing/conflicting mappings? | Avoids unsafe string-based assignment. | No record-level mapping source established. |  | Mapping ledger and approved adjudication process. | Open |
| HIST-03 | Historical audit | Supply/export audit evidence with event ID, timestamp/timezone, actor identity, action, target type/ID/number, result, facility provenance if recorded, and source system. Explain any records whose target object is absent. | Local 48 audit targets do not match present local HSE numbers; audit must not be rewritten or guessed. | No historical audit evidence package received. |  | Audit linkage/reconciliation and historical visibility policy. | Open |
| HIST-04 | Historical notifications | Should old notifications be retained, archived or excluded? If retained, can authoritative recipient and target/facility provenance be supplied? | Role-only historical notices cannot safely be assigned to facilities. | No retention/visibility decision established. |  | Notification archive/import policy. | Open |
| HIST-05 | Unmapped data | How should unmapped records be retained, discovered, accessed and remediated? Are they excluded from facility users and totals until resolved? Who may access them, and what decision/audit evidence closes an exception? | Prevents accidental global visibility and misleading KPIs. | No policy established. |  | Backend policy, reporting treatment and exception workflow. | Open |
| HIST-06 | Data retention | What retention, legal hold, archival, deletion and export rules apply to operational records, permit histories, attachments, audit events and notifications? | Facility migration must preserve records under approved retention. | No retention schedule supplied. |  | Migration, storage lifecycle and access design. | Open |

## 5. Recommended client data submission templates

These are **proposed column headers only**, not approved required fields or populated facility assumptions. Client should provide an owner, source system, extraction date, timezone, data dictionary and a sample row for each file. Use stable client IDs and exact references; do not use fuzzy text matching. Store confidential files through an approved secure transfer channel, not in this repository.

### Facility master (`facility_master.csv`)

```text
facility_id,facility_code,official_name,status,effective_from,effective_to,parent_id,parent_level,source_system,source_record_id,owner
```

### User assignments and authority (`hse_user_assignments.csv`)

```text
employee_id,username,role,facility_id,access_type,permit_type,sop_scope,grant_name,effective_from,effective_to,active,approver,source_reference
```

Include separate rows for read/write facility assignment, creator/reviewer/approver/issuer grants, SOP review/publish grants and any Head Admin scope; client must define `access_type` and allowed grant vocabulary. Never send passwords or tokens.

### Permit policy by type (`permit_policy.csv`)

```text
permit_type_code,facility_id,version,purpose,applicability,scope_fields,prerequisite_id,prerequisite_description,required_document_id,required_document_description,review_role,approval_role,issuer_role,independence_rule,activation_rule,suspension_rule,resume_rule,closure_rule,validity_rule,retention_rule,policy_owner,approval_reference,effective_date
```

Reference controlled documents by ID and attach the client-approved procedure through the agreed secure channel. Every one of the six existing codes needs an explicit disposition: approved policy, not applicable with reason, or still pending. No blank means approval.

### Equipment inventory (`hse_equipment_inventory.csv`)

```text
client_equipment_id,equipment_name,category,facility_id,area_id_or_name,manufacturer,model,serial_number,status,inspection_type,inspection_interval,required_agency_or_competence,certificate_number,certificate_document_reference,issued_date,valid_from,expiry_date,current_qr_or_barcode,source_system,source_record_id,owner
```

One row per equipment/inspection requirement or an explicitly documented normalized companion file. Include retired/duplicate assets for reconciliation, marked with status and effective dates; do not omit them without an agreed scope.

### SOP register (`hse_sop_inventory.csv`)

```text
sop_id,revision,document_filename_or_secure_reference,effective_date,review_date,owner_employee_id,reviewer_employee_id,approver_employee_id,facility_applicability,area_applicability,status,supersedes_sop_id,supersedes_revision,confidentiality,retention_class,source_system,source_record_id
```

Provide the file for every in-scope revision plus an owner attestation that the submitted corpus is complete for the stated scope/date. Include superseded and withdrawn revisions according to the client retention decision.

### Historical HSE data and crosswalk (`hse_historical_data_crosswalk.csv`)

```text
source_system,source_table,source_record_id,record_type,record_number,facility_id,facility_source_field,facility_evidence_reference,location_original,plant_original,area_original,zone_original,record_status,created_at,closed_at,parent_source_record_id,attachment_references,disposition,mapping_approver,approval_date
```

Do not fill `facility_id` from an unapproved name match. Use `disposition` for client-approved mapping, unmapped exception or excluded record; define this vocabulary before submission.

### Audit evidence (`hse_audit_history.csv`)

```text
source_audit_id,occurred_at,timezone,actor_id,actor_name,actor_role,action,target_type,target_id,target_number,result,facility_id,facility_evidence_reference,source_system,source_record_reference
```

Supply original audit export and object crosswalk where available. Do not rewrite prior audit history to add inferred values.

### Notification and dashboard specification (`hse_notifications_kpi.csv`)

```text
event_or_kpi_id,event_name_or_kpi,trigger_or_formula,threshold_or_period,facility_scope,recipient_employee_or_role,channel,reminder_cadence,escalation_to,acknowledgement_rule,timezone,exclusions,owner,approval_reference
```

For KPI rows provide sample expected results from an agreed synthetic or authorized historical example so the formula can be reconciled.

## 6. Technical dependencies

1. Approved facility master/hierarchy and immutable IDs before facility FKs or API selectors can be specified.
2. Approved actor assignments and operation grants before query and object-level authorization can be implemented.
3. Per-type permit requirements and authority matrix before validators/workflow changes; operational issue, activation and resume remain blocked until a separate implementation and approval gate.
4. Authoritative equipment source, match rules and inspection matrix before equipment import and permit prerequisite relationships.
5. Complete SOP corpus and document governance before repository completeness, applicability, reminders or migration can be accepted.
6. Notification event/recipient/channel definitions and KPI data dictionary before scheduler, reporting or compliance metrics are changed.
7. Historical source exports and adjudicated mapping evidence before any backfill. Facilityless legacy records must not default to global scope.
8. Backend scope predicates must cover list, object detail, writes, child documents, histories, relationships, dashboards, counts, exports, audit and notifications. Frontend facility selection is not an authorization control.

## 7. Implementation blockers

- No decisions in this register have client answers or approval evidence.
- No authoritative Chakan facility hierarchy, ID source or user-facility assignments have been supplied.
- The local Phase 1B snapshot is empty of permit/register business rows and is not evidence of Chakan operational completeness.
- The 48 local HSE audit entries do not match current local HSE numbers; their target provenance/facility association remains unresolved.
- Existing text fields are not reliable facility keys; automatic location/name matching is unsafe.
- Six permit types remain demo-only; there is no approved safety policy, per-facility named authority, or operational issuer mapping.
- Equipment inventory completeness and inspection/certificate requirements are unknown.
- SOP corpus completeness, revision governance, applicability and retention are unknown.
- Notification recipient/channel/escalation policy and compliance/KPI formulas remain unapproved.
- Historical unmapped, audit and notification retention/visibility rules are unresolved.

## 8. Acceptance criteria for Phase 1 completion

Phase 1 requirements clarification and data readiness are complete only when all items below are satisfied and evidence is linked in the tracker:

1. Client signs off facility count, official names/immutable IDs, hierarchy, access boundary, transfer rules and shared-data policy.
2. Client supplies approved Safety Engineer, Head Admin, creator/reviewer/approver/issuer, SOP authority and corrective-action assignment matrices, including independence and revocation rules.
3. Client returns an explicit signed disposition for each of the six permit types and completes all prerequisite/document/approval/issuer/activation/suspension/resume/closure fields. Operational actions remain blocked pending separate implementation acceptance.
4. Client supplies authoritative equipment inventory, required inspection/certificate matrix, identifier/QR rules and an owner-approved reconciliation procedure.
5. Client supplies the complete in-scope SOP corpus and metadata, plus completeness attestation, applicability, review/approval and retention policy.
6. Client approves certificate, corrective-action, permit and SOP notification events, thresholds, recipients, escalation, channels and acknowledgement; no assumed email capability is represented as delivered.
7. Client approves KPI definitions, compliance formula, periods/timezone and sample expected results, including incident-free-hours policy or explicit exclusion.
8. Client supplies representative historical HSE data and original audit/crosswalk evidence from an authorized non-production or otherwise approved source; every imported record receives an authoritative mapping or a documented unmapped disposition.
9. Client approves unmapped-record access, report treatment, remediation ownership, audit preservation and retention rules. No heuristic mapping is used.
10. Technical design documents how every API query, object lookup, relationship, file, export, metric, notification and audit view enforces the approved facility policy server-side.
11. A record-level pre-migration inventory and reconciliation plan exists for the actual target dataset; Phase 1B's local counts are not substituted.
12. Client owners/approvers and decision dates are recorded; no Open or Pending decision is labeled approved.

## 9. Exact source references

- `docs/HSE_IMPLEMENTATION_TRACKER.md` — Phase 1A/1B findings, six demo-only templates, operational blockers, facility gap analysis and dependencies.
- `docs/HSE_FACILITY_ACCESS_CONTROL_ASSESSMENT.md` — model/API/auth impact and policy-neutral scope proposal.
- `docs/HSE_FACILITY_DATA_INVENTORY.md` — local read-only inventory, counts, 48 unmatched audit targets, source queries and limitations.
- `backend/business-service/alembic/versions/hse_phase1_20261215.py` — six template codes, labels and example-only field definitions.
- `backend/business-service/app/modules/hse/models.py`, `router.py`, `phase2.py`, `phase3.py`, `registers.py`, `reminders.py` — persistence, current validators and role/transition/reminder behavior.
- `backend/business-service/app/security/dependencies.py` and `backend/business-service/app/modules/warehouse/infrastructure/persistence/models.py` — current identity, role, account, application and warehouse scope context.

## Phase 1 completion checklist

- [ ] Facility hierarchy, official IDs and source approved.
- [ ] Facility/user/Head Admin scope and transfer policy approved.
- [ ] Creator/reviewer/approver/issuer/SOP/corrective-action authority matrix approved.
- [ ] All six permit policies completed and signed; operational permit actions remain blocked until their separate implementation gate.
- [ ] Equipment inventory and per-asset inspection/certificate requirements supplied and reconciliation rules approved.
- [ ] Complete SOP corpus, metadata, applicability, authority and retention rules supplied.
- [ ] Notification recipients/escalation/channels and KPI/compliance formulas approved.
- [ ] Historical HSE records and audit evidence supplied with authoritative crosswalk or documented unmapped dispositions.
- [ ] Unmapped-record, audit-history and notification-retention policy approved.
- [ ] Actual target-dataset inventory/reconciliation and server-side authorization acceptance plan approved.
- [ ] Decision owners, approval evidence and dates recorded; no unresolved items represented as approved.

**Phase 1C status: OPEN — client decisions and source data are outstanding.**
