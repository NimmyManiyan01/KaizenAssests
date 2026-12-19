# HSE Facility Data Inventory and Migration Readiness Assessment

**Assessment date:** 2026-12-17  
**Status:** investigation only. No database records, application code, or schema were changed. No migration was created or executed. No production database was accessed.

## 1. Executive summary

The effective backend database configuration was checked before connecting and resolved to `127.0.0.1:5432`, database `ams_business`, environment `local`. The password and full connection URL were not printed. All data inspection used SQLAlchemy `SELECT` queries inside transactions marked `READ ONLY`.

The local database contains **zero WorkPermit rows and zero HseRecord rows** across all nine register modules. It contains six shared permit templates, no HSE attachments, no work permit history, and **48 HSE-tagged audit rows**. None of those 48 audit target references matches a current HSE permit or register number because no current records exist. The local database contains zero notifications with an `HSE%` notification type.

Therefore, there are no current local permit/register business rows whose facility mapping can be tested or backfilled. The 48 historical HSE audit rows cannot be authoritatively attached to current HSE objects from the available target references. This local snapshot may be an empty/dev dataset and cannot establish the contents of any other environment. The facility master, facility identity policy, user assignments, and unmapped-record policy remain undefined in Phase 1A. **Decision: NOT READY FOR FACILITY IMPLEMENTATION.** The blockers are policy/master-data decisions and unlinked historical audit history, not a demonstrated volume of unmapped local HSE records.

## 2. Existing record counts by module

Counts below come from direct ORM `SELECT` results against the verified local database. A zero in this inventory means zero rows in that database at assessment time; it is not a claim about production or other databases.

| Module/table | Total | Status distribution | Active/inactive interpretation |
|---|---:|---|---|
| Work Permits (`hse_work_permit`) | 0 | None | No permit rows to classify. |
| Plant Observations (`hse_record`, `module=observations`) | 0 | None | No rows. |
| Equipment Master (`hse_record`, `module=equipment`) | 0 | None | No rows; active/inactive status distribution unavailable. |
| Third-Party Inspections (`hse_record`, `module=inspections`) | 0 | None | No rows. |
| Incidents & Accidents (`hse_record`, `module=incidents`) | 0 | None | No rows. |
| Near Misses (`hse_record`, `module=near-misses`) | 0 | None | No rows. |
| Training (`hse_record`, `module=training`) | 0 | None | No rows. |
| Toolbox Talks (`hse_record`, `module=toolbox`) | 0 | None | No rows. |
| Safe Working Man-hours (`hse_record`, `module=hours`) | 0 | None | No rows. |
| SOPs and revisions (`hse_record`, `module=sops`) | 0 | None | No rows. |
| HSE attachments (`hse_attachment`) | 0 | None | No child rows. |
| Work permit history (`hse_work_permit_history`) | 0 | None | No child rows. |
| Shared permit templates (`hse_permit_template`) | 6 | Not applicable | Shared configuration, not facility records. Six provisioned templates are present. |
| HSE audit history (`system_audit_log`, `module=HSE`) | 48 | Not applicable | Historical events; 48/48 have a target reference, 12 distinct references, zero references matching current permit/register numbers. |
| HSE notifications (`notification`, `notification_type LIKE 'HSE%'`) | 0 | Not applicable | No historical HSE-typed notifications in this local database. |

Status values for existing HSE records are absent because there are no WorkPermit/HseRecord rows. Do not interpret the lack of rows as proof that statuses are unavailable in the model or in other environments.

## 3. Location data quality

There are no permit or register rows from which to extract location, plant, area, or zone values. Counts of missing/empty locations are consequently zero among zero rows; they are **not evidence of complete location data**.

| Source field | Model storage | Local data result |
|---|---|---|
| Permit `location` | Required free-text string on `WorkPermit` | No values; 0 permit rows. |
| Permit `plant`, `area`, `zone`, `work_location` | Optional free-text columns on `WorkPermit` | No values; 0 permit rows. |
| Register `location` | String on `HseRecord` | No values; 0 register rows. |
| Register `plant`, `area`, `zone` | Module-specific keys in `HseRecord.data` JSON, where applicable | No values; 0 register rows. |
| `company` and other report dimensions | Module-specific JSON values | No values available for analysis. |

Duplicate and inconsistent location value counts are **not applicable to an empty data set**. No normalization, fuzzy matching, or facility assignment was performed. Source code confirms these fields are filters and descriptions, not facility foreign keys: `backend/business-service/app/modules/hse/models.py`, `registers.py`, `router.py`, and `phase2.py`.

## 4. Facility mapping classification

Classification concerns existing local records only; zero records in a category means there are no such business rows in this snapshot.

| Classification | Local rows | Evidence / treatment |
|---|---:|---|
| 1. Authoritatively mappable | 0 | No local permits/registers and no canonical facility FK/master mapping were found. No row qualifies. |
| 2. Potentially mappable, client confirmation required | 0 | No local records with candidate location strings exist to evaluate. Any future candidate mapping needs approved master-data evidence and client confirmation. |
| 3. Unmapped due to missing facility information | 0 business records | No permit/register rows. The 48 audit rows do not contain a facility field, but are classified under the historical audit limitation below rather than counted as business records. |
| 4. Ambiguous/inconsistent location | 0 business records | No location values exist locally to compare. This does not remove the ambiguity risk in populated environments. |
| 5. Not applicable to direct facility mapping | 6 templates; 0 notifications | Templates are currently shared catalog configuration. No HSE notification rows exist. Whether templates stay shared is a client policy decision. |

**Historical audit records:** 48 HSE audit rows have target references, but none matches a current HSE business number in this snapshot. This does not prove the business rows were deleted, nor identify a facility. They are not authoritatively mappable from the inspected keys and must remain unchanged/unassigned unless an authoritative historical source is found and a policy is approved.

No user-to-facility assignments or facility master rows were inspected as an HSE facility source because the application has no such HSE model. `UserAccountModel` has role, applications, page permissions, and optional `warehouse_ref_id`; the warehouse configuration is a singleton and not an approved HSE facility hierarchy. Assembly project/unit assignments belong to another domain and do not establish Safety Engineer facility grants.

## 5. Relationship integrity findings

### Database observations

| Relationship | Local result | Readiness interpretation |
|---|---|---|
| Equipment → inspections via `HseRecord.related_id` | 0 inspections, 0 equipment; no missing/wrong parent links observed in an empty set. | Integrity not empirically exercised. Enforce same-facility parent validation when populated. |
| SOP revision chain via `HseRecord.related_id` | 0 SOP rows/revisions. | No chains to validate; keep entire revision family in one approved scope. |
| Permit → equipment references | 0 permits. Permit equipment references are currently free-text `associated_equipment` in `WorkPermit`, resolved by tracking number in application logic. | No relational FK or data to map. Validate every reference and facility together in a populated dataset. |
| Permit → SOP references | 0 permits. Template `field_schema` can describe SOP references; permit details resolve published SOPs by HSE record numbers. | No permit links to validate. Scope referenced SOP and permit together; determine shared/global SOP policy. |
| Attachment → parent | 0 attachments, 0 HSE parents; no orphan attachments observed. | Child visibility must inherit scope from the parent. Keep attachment bytes out of direct ID-only authorization. |
| WorkPermitHistory → permit | 0 history, 0 permits; no orphan history observed. | Scope history through the parent permit. |
| Observation → corrective-action workflow | 0 observations, incidents, or near misses. Corrective-action state, assignment and evidence references are primarily fields in `HseRecord.data`, audit events, and `HseAttachment` rows, not a separate corrective-action entity. | Preserve the record and its evidence/audit chain under one facility scope. |
| Attendance → training/toolbox | 0 training and toolbox records. Attendance is stored in `HseRecord.data` (including `_attendance`); employee references may be account IDs and external participants are data references, not dedicated relational child rows. | Scope sessions, attendance exports and participant history. Define any employee-directory scope separately. |

The observed zero orphan counts are vacuous because the related tables are empty. They do not certify relationship integrity for a populated environment. The source uses restrictive foreign keys for attachment/permit-history parents and a self-FK for HSE record relationships, but application-level text references remain outside those FK guarantees.

## 6. Audit and notification analysis

### Audit

- Local count: **48** rows with `SystemAuditLogModel.module == "HSE"`.
- **48/48** have non-empty `target_reference`; there are **12 distinct** target references.
- **0/48** target references matched a current `WorkPermit.number` or `HseRecord.number` (both current number sets are empty).
- `SystemAuditLogModel` has actor identity, roles, action, request path, target reference, result, JSON details, and timestamp; it has no facility ID or HSE foreign key.
- HSE workflow history is reconstructed by target reference. Historical audit entries therefore cannot be scoped solely by a current parent join when the target cannot be resolved. Do not add facility values to these audit rows as part of this assessment.

### Notifications

- Local count using `notification_type ILIKE 'HSE%'`: **0**.
- Existing `NotificationModel` stores `user_role`, message, link, type, idempotency key and timestamp; it has no `user_id` field or facility key. Current HSE reminders are role-scoped to `SAFETY_ENGINEER` and `HEAD_ADMIN` and identify a record number/link in the message.
- No recipients can be identified for historical HSE notifications in this database because none exist. The current schema can identify a role audience, not individual recipient membership or a facility.
- Historical HSE notifications in a populated database cannot safely be assigned to a facility based on role, link, message, or current record location alone. Decide recipient/facility semantics before generating new notifications after cutover.

## 7. Migration readiness and proposed sequence

The local snapshot is clean of HSE business rows, but this is not a migration-ready authorization design. The canonical facility source, identifiers/hierarchy, HSE user assignments, Head Admin policy, shared template/SOP behavior, and legacy/unmapped record policy are unresolved. Historical HSE audit rows are not linked to current business objects by their target keys.

### Proposed sequence

1. **Approve policy and master source.** Define canonical facility identity and lifecycle, mapping to any existing organizational master, user assignment administration, role-specific scope, Head Admin monitoring, shared templates/SOPs, record transfers, audit visibility, and notification recipients. Do not infer this from names or location strings.
2. **Inventory each target environment.** Repeat read-only counts and value/relationship profiling against explicitly approved non-production databases. Production remains out of scope for this assessment. Record snapshot identity, timestamp, query text, counts and reconciliation evidence without exposing secrets.
3. **Design data contracts.** Specify facility master and active user-facility assignment tables/relations; nullable facility references for permits and HSE records; whether audit/notifications receive direct facility provenance; cross-scope relationship rules; and uniqueness behavior for `scope_key`, hours overlaps and globally unique record numbers.
4. **Prepare additive schema migration.** Create the approved master/assignment structures and nullable references with indexes. Preserve IDs and existing child foreign keys. Do not make existing data non-null until authoritative mapping and reconciliation are complete.
5. **Backfill only authoritative mappings.** Use approved record-level source evidence. Keep unknown/ambiguous historical data explicitly unmapped and apply the approved visibility policy. Do not fuzzy-match plant/area/location strings or retrofit facility identities into historical audit/notification rows.
6. **Validate relationships and constraints.** Check inspection→equipment, SOP revision roots, attachments/history→parents, permit equipment/SOP references, and corrective evidence. Reject mixed-facility edges unless an explicit shared-object rule exists. Review hours uniqueness/advisory locks for facility-aware semantics.
7. **Reconcile before and after.** Compare per-table/module counts, unmapped totals, parent-child totals, duplicate/unique key results, and facility distribution. Require signed-off discrepancy handling before enforcing final constraints.
8. **Back up and recover.** Take and verify a database backup immediately before migration/backfill; rehearse restore and forward-recovery on a disposable copy. The existing `hse_phase2_records.py` downgrade explicitly refuses destructive rollback, so use staged forward-compatible deployment and documented forward fixes rather than dropping HSE data.
9. **Enable backend authorization only after data/policy sign-off.** Apply facility scope to query predicates, object loads, writes, files, reports/exports, notifications, and audit history. Test unmapped records and cross-facility attempts before frontend selection controls are considered complete.

### Blockers

1. No approved canonical facility master, facility IDs, hierarchy or authoritative mapping source.
2. No approved user-to-facility assignment model or role scope policy for Safety Engineers, Head Admin, reviewers/publishers, or assigned staff.
3. No populated local HSE data with which to validate location quality, historical mapping or operational row-level rules.
4. 48 local HSE audit events have target references that do not resolve to current HSE numbers; facility association is not established.
5. Notification recipient/facility semantics are absent from the model; zero local notifications does not resolve the design.
6. No approved unmapped-data visibility/retention policy or rule for shared templates and SOPs.

## 8. Risks and unknowns

- The inventory describes only `ams_business` at `127.0.0.1` in the local environment at the time of query. It does not describe Azure, production, staging, backup dumps, or another developer database.
- Counts of zero may reflect a fresh/empty database or data stored elsewhere. No data were inferred from SQL dump files or credentials.
- Missing-location count is zero on zero rows; location quality, spelling variants, duplicate location labels and possible facility references are unknown for populated datasets.
- Zero orphan relationships are not meaningful validation when both sides are empty.
- The 48 audit rows' targets may refer to historical objects not present in this local database. The assessment does not claim deletion or recover their original facility.
- The data model has no HSE facility FK. Text matching would not produce authoritative identity.
- `notification` has no individual recipient/facility key. Historical notification scope cannot be reconstructed reliably from generic role labels.
- Counts may change after this read-only snapshot. Any implementation needs a fresh, approved pre-migration inventory and reconciliation.

## 9. Recommended next steps

1. Obtain client decisions listed in the Phase 1A assessment and confirm a canonical facility source and assignment policy.
2. Obtain an approved sanitized non-production dataset that contains representative permits, each HSE register, related files/history, audit rows and notifications; repeat this inventory there.
3. Investigate the 48 audit target references using authorized historical source evidence without modifying audit data. Document unresolved targets as unmapped.
4. Approve the facilityless/historical record policy and template/SOP sharing rule before schema design is finalized.
5. Build a record-level mapping specification and reconciliation thresholds; only then proceed to a separately reviewed implementation phase.

## 10. Exact inspected tables, models and queries

### Tables/models inspected

- `hse_work_permit` — `WorkPermit` in `backend/business-service/app/modules/hse/models.py`.
- `hse_work_permit_history` — `WorkPermitHistory` in the same model file.
- `hse_permit_template` — `PermitTemplate` in the same model file.
- `hse_record` — `HseRecord`, including module, status, location, JSON data and `related_id`.
- `hse_attachment` — `HseAttachment`, including parent `record_id` and purpose.
- `system_audit_log` — `SystemAuditLogModel` in `backend/business-service/app/modules/admin/infrastructure/persistence/models.py`.
- `notification` — `NotificationModel` in `backend/business-service/app/common/persistence/models.py`.
- Model/logic definitions also reviewed: `backend/business-service/app/modules/hse/registers.py`, `router.py`, `phase2.py`, `phase3.py`, `reminders.py`; user/facility context reviewed in `backend/business-service/app/modules/warehouse/infrastructure/persistence/models.py` and `app/security/dependencies.py`.

### Read-only query operations

The script loaded the ORM models and executed the following logical query set in a single transaction with `SET TRANSACTION READ ONLY`; it emitted aggregate counts/value frequencies only, not record contents, credentials or personal data:

```sql
SELECT * FROM hse_record;
SELECT * FROM hse_work_permit;
SELECT * FROM hse_attachment;
SELECT * FROM hse_work_permit_history;
SELECT * FROM system_audit_log WHERE module = 'HSE';
SELECT * FROM notification
  WHERE notification_type IN ('HSE_INSPECTION_EXPIRY', 'HSE_OVERDUE_CORRECTIVE_ACTION');
SELECT count(*) FROM hse_permit_template;
SELECT number FROM hse_work_permit;
SELECT number FROM hse_record;
SELECT * FROM notification WHERE notification_type ILIKE 'HSE%';
```

In-memory aggregate checks grouped HSE records by module/status, counted empty and normalized location/plant/area/zone values and normalized location spelling variants, checked parent existence/module for inspection and SOP links, checked attachment/history parents, and matched audit target references against current HSE numbers. No write statements were run. The observed values are recorded above.

### Verification limits

- Database target safety check: effective `DATABASE_URL` parsed using SQLAlchemy `make_url`; only host, port, database name, environment and local/non-local boolean were output. Query was refused unless host was loopback (`localhost`, `127.0.0.1`, or `::1`). Observed host was `127.0.0.1`, port `5432`, database `ams_business`, environment `local`.
- Read-only safety: each query session began a transaction and executed PostgreSQL `SET TRANSACTION READ ONLY` before any select.
- No migrations were run; no records were inserted, updated, or deleted; no application files were edited; no production/Azure connection was made.
- Every quantitative claim in this report is tied to the local query result above. Source-code statements are attributed to listed model and service files. Unknowns are labeled explicitly.

## Decision

# NOT READY FOR FACILITY IMPLEMENTATION

The local database contains no HSE business records with which to prove historical mapping or relationship integrity, and 48 existing HSE audit rows cannot be associated with current HSE objects using their target references. More fundamentally, there is no approved canonical facility master, user assignment policy, Head Admin scope, shared-data policy, or unmapped-record policy. Facility IDs or string-based mappings cannot be responsibly invented. Resolve these blockers and obtain a representative approved non-production inventory before implementation planning advances to schema changes.
