# WareHub HSE implementation tracker

## Phase 1

- Safety Engineer workspace and Head Admin read-only monitoring.
- Six demonstration Work Permit templates, human approval, self-approval prevention, expiry, protected attachments, and printing.
- Provisional permit templates remain demonstration-only pending client approval.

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

The local database migration is `hse_phase2_records`. It adds only `hse_record` and `hse_attachment`. The pre-migration PostgreSQL archive is `backend/business-service/backups/ams_business-before-hse-phase2-20261215-150103.dump`. The archive manifest was checked with `pg_restore --list`.

## Pending client decisions

- Confirm inspection reminder thresholds and recipients. The workspace flags passed inspections within 30 days and computes current expiry on demand. Scheduled notifications are deferred.
- Confirm which incidents reset the incident-free clock, the scope of that clock, and any exclusions. The provisional facility-wide setting `HSE_INCIDENT_FREE_FROM` accepts an ISO date in the backend environment and sums recorded person-hours on and after that date. Without a configured date, the dashboard reports incident-free hours as unavailable.
- Confirm the participant identifiers needed to report unique people trained across sessions. The dashboard reports employee training attendances recorded on completed sessions.
- Supply approved SOP documents, final permit checklists, and the approval and retention policies for real work.

Safety Engineers manage HSE records. Head Admin can monitor HSE read-only, with sensitive incident text and files withheld. WMS transactions, roles, inventory and permit dependencies have no HSE Phase 2 changes.

## Verification

- Local PostgreSQL is at `hse_phase2_records`. The running backend on port 8000 exposes the HSE Phase 2 API.
- 47 targeted backend tests passed, including rollback-only register writes, HSE role permissions, Work Permits, and WMS regression coverage for ASN, Material Master and Site hierarchy.
- 17 frontend tests passed. Chrome smoke tests using test responses verified both roles on port 5173, including all nine register links, the equipment QR, report selection, and Work Permits. The browser check used fixture sessions. Persistence and access restrictions were verified separately against local PostgreSQL.
