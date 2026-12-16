# WareHub administrative hierarchy

## Prompt 1 supplier delegation and main user provisioning (2026-12-13)

- Head Admin can provision a primary Supplier Admin against an existing eligible supplier organization. Site Manager, Warehouse Manager, Gate Security, GRN Personnel and Quality Inspector can be created as active staff accounts. Site Manager uses the existing Assembly workspace. Project and unit assignment, Site Engineers, and intermediate QC remain in Prompt 3.
- Primary Supplier Admins and their team use single account rows with organization and creator references. The database enforces one primary seat per supplier organization and one primary Site Manager. Team Management supports creation, page grants, editing, activation, deactivation, and session revocation. The backend checks organization ownership and READ/WRITE ceilings on both account changes and portal requests.
- System Admin User Directory and Head Admin User Management display delegated roles, organization, creator, status, and page permissions. The legacy supplier login table was unchanged. The verified local database advanced to `20261213_supplier_delegation`.
- Chromium used the running frontend on `127.0.0.1:5174` and backend on `127.0.0.1:8001`. Head Admin provisioned the primary account for `mtu`, then Supplier Admin signed in and created five team members. The Materials Reader could read materials and received HTTP 403 for writes, ungranted pages, team management, and internal Admin APIs. Both central directories displayed the member and grants. Revoking the member's session returned HTTP 401 on its next request, and fresh sign-in worked. Four additional verification members were deactivated.
- Chromium also verified immediate active status for Site Manager, Warehouse Manager, Gate Security, GRN Personnel, and Quality Inspector, and confirmed the Site Manager login opened the Assembly dashboard.
- Verification passed with 62 backend tests and 10 frontend auth tests. One PostgreSQL fixture test was skipped because its disposable test URL was not configured. The browser flow exercised the migrated local PostgreSQL database. The full frontend TypeScript check still reports existing unrelated diagnostics.

## Prompt 1 Head Admin activation and business workspace

- The activation error came from the older port-8000 process, whose OpenAPI document omitted the lifecycle endpoint. Local Vite configuration now points to port 8001. The browser verification used one pair throughout, frontend `127.0.0.1:5174` and backend `127.0.0.1:8001`.
- Head Admin signs in to `/head-admin`. Its navigation links to operational users, supplier monitoring, facility monitoring, and operational activity. The dashboard uses existing warehouse tables for its facility counts. The existing staff forms create active Warehouse, Gate, GRN, Quality, Assembly, and Dispatch users within the delegated scope. The backend validates the actor, role, and account boundaries.
- Chromium verified activation of the existing local `head` account, System Admin sign-out, Head Admin sign-in, dashboard data, and business navigation. Head Admin created one active Gate Security account and one active Quality Inspector account through the staff form. Both verification accounts were then deactivated through the same UI. A Head Admin request to the technical workspace returned 403.
- Targeted tests passed with 61 backend checks and nine frontend auth checks. The separate PostgreSQL fixture test requires a disposable database URL and was skipped. The demo database was verified through Chromium against the running local PostgreSQL service.
- Supplier organization monitoring was available at this checkpoint. The later delegation milestone above adds primary supplier provisioning and Team Management, and reuses the Assembly workspace for Site Manager. Site Engineer and project/unit assignment remain in Prompt 3.

## System Admin demo readiness (2026-12-13)

- Retained Dashboard, User Directory, Head Admin Management, Security Audit Logs, Session Management, and System Health. User Directory details now include role and access summaries. Roles and Permissions and System Configuration were removed as standalone pages because they duplicated role descriptions or displayed configuration without an action. Old tabs resolve to User Directory or System Health.
- The workspace uses the WareHub Admin banners, data-backed KPIs, compact tables, filters, pagination, and shared dialogs. Account IDs and audit request IDs appear in details dialogs. Account and session actions use dropdowns. Deactivation and session revocation require confirmation.
- Verified PostgreSQL `ams_business` on `127.0.0.1:5432`. A guarded transaction deleted only `head-demo`. It had no incoming account references or sessions. All 74 pre-cleanup audit rows were retained. `admin` stayed active and `head` stayed inactive. The final active account count was one.
- The activation 404 came from a stale local backend on port 8000. Its OpenAPI document exposed Head Admin creation but omitted lifecycle and edit. The current backend on port 8001 exposes `POST /api/v1/system-admin/head-admins/{account_id}/lifecycle` and the corresponding edit endpoint. A real browser form POST to the existing `head` row reached lifecycle validation and returned HTTP 422 for an invalid password, leaving the row inactive. Successful creation, activation, editing, Head Admin login, deactivation, access and refresh revocation, and scope checks passed with isolated test accounts.
- Verification included 61 backend tests passed and one disposable PostgreSQL test skipped because no disposable test URL was configured, plus 9 frontend auth tests passed. Chromium verified local System Admin login, all six pages at desktop and 390-pixel widths, mobile page overflow, actions and account details dialogs, and the live activation request. The full TypeScript check still reports existing errors elsewhere in the frontend.

Demo entry point is `http://127.0.0.1:5174/login`. The frontend must use the current local backend on port 8001 while the stale port-8000 listener remains.

```powershell
# From backend/business-service
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# From frontend, in a separate terminal
$env:VITE_BUSINESS_API_URL = 'http://127.0.0.1:8001'
npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

## Prompt 0 local demo implementation (2026-12-13)

Status: Prompt 0 functionally verified on the isolated native local PostgreSQL database.

- Startup bootstrap is now gated by `LOCAL_DEMO_MODE=true` plus `AUTO_BOOTSTRAP_ADMIN=true`; production-like environments reject local demo mode during settings validation.
- The bootstrap creates at most one `SYSTEM_ADMIN` account (`admin` / `admin123` from local settings), stores an Argon2 password hash, and never creates operational accounts or legacy `ADMIN` accounts.
- Existing warehouse and protected receiving-dock initialization remains intact. No business-table reset, cascade delete, constraint disabling, or production operation was performed.
- The existing `/api/v1/system-admin/workspace` API and `/admin` System Admin workspace provide the scoped directory, security sessions/audit/health view, and Head Admin provisioning endpoint. Head Admin provisioning remains pending/inactive until the subsequent workspace and authorization implementation is complete.
- Backup: `local-demo-backup-20261213-184743.dump` (custom-format, 448,617 bytes) created before reset from `ams_business` at `127.0.0.1:5432`; native Windows service `postgresql-x64-19` was running. No Azure or production connection was used.
- Reset result: deleted 9 staff accounts, 1 supplier login, 19 persisted sessions, and 0 refresh tokens. Supplier organizations, warehouse configuration/layout, inventory, business records and 49 pre-reset audit records were preserved. A single active `admin` account was inserted; a pending `head-demo` account was created only to verify provisioning.
- Post-restart counts: 1 active account, 1 `SYSTEM_ADMIN`, 1 pending `HEAD_ADMIN`, 0 supplier logins, 5 sessions created by verification logins, and 61 audit records.

Changed files: `backend/business-service/app/config/settings.py`, `backend/business-service/app/bootstrap.py`, `backend/business-service/.env.example`, and `backend/business-service/tests/test_health_and_security.py`.

Validation executed: `59 passed` for `tests/test_health_and_security.py`, `tests/test_administrative_policy.py`, and `tests/test_account_session_revocation.py`. `admin/admin123` authenticated after reset and after backend restart; the System Admin workspace returned one directory entry and `provision_head_admin=true`; `/api/admin/users` returned 403; Head Admin creation returned `PENDING`; frontend `/login` returned HTTP 200. The System Admin guard was corrected to accept the persisted `SYSTEM_ADMIN` role, and bootstrap now self-populates its recovery reference without changing credentials.

Local startup: set `ENVIRONMENT=local`, `LOCAL_DEMO_MODE=true`, `AUTO_BOOTSTRAP_ADMIN=true`, and `DATABASE_URL` to the isolated local PostgreSQL database; run `alembic upgrade head`, then `uvicorn app.main:app --reload --port 8000`. From `frontend`, run `npm install` once and `npm run dev -- --host 0.0.0.0 --port 5173`.

Startup commands used: `backend\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` from `backend/business-service`; `npm run dev -- --host 127.0.0.1 --port 5173` from `frontend`. Manual login: open `http://127.0.0.1:5173/login`, enter `admin` / `admin123`, and confirm the System Admin workspace. The configured local `.env` enables `LOCAL_DEMO_MODE=true`; do not copy it to production.

Remaining Part 1 work: complete Head Admin workspace and backend authorization, activate Head Admin only after those paths are ready, and implement delegated operational/Supplier Admin/Site Manager creation and scoped directories.

## Phase 1 impact analysis

Baseline: `Version-1` at `e49aa0d`, tracking `origin/Version-1`. The working tree already contained enterprise-readiness changes, including staff refresh, OIDC, and two Alembic files. Assessments below refer to the working tree.

| Area | Source of truth and impact |
| --- | --- |
| Staff identity | [UserAccountModel](../backend/business-service/app/modules/warehouse/infrastructure/persistence/models.py#L158) has a stable ID, employee ID, credentials, string role, status and JSON page permissions. It lacks an authoritative supplier ID and account creator. |
| Supplier identity | [SupplierUserModel](../backend/business-service/app/common/persistence/models.py#L729) has its own ID, credentials and supplier foreign key. [Admin user API](../backend/business-service/app/modules/admin/infrastructure/api/router.py#L465) creates a separate directory row, supplier organization, contact and supplier login row. Updates link by username. Ownership and the authoritative identity cannot be inferred from this arrangement. |
| Admin access | [Admin router](../backend/business-service/app/modules/admin/infrastructure/api/router.py#L28) accepts legacy admins for directory, supplier, assembly-unit and audit APIs. [Authorization dependency](../backend/business-service/app/security/dependencies.py) gives broad permission bypass to ADMIN and several operational roles. Direct checks also appear in bootstrap, dock, gate, warehouse, storage, assembly requisitions, assembly, reporting and assistant. New roles must stay out of those sets. |
| API guard coverage | [Authentication middleware](../backend/business-service/app/middleware/auth_enforcement.py) checks that protected requests present a bearer header or an allowed test header. Token and role checks depend on route dependencies. The representative endpoint tests do not establish that every operational route validates credentials and applies the intended role scope. |
| Authentication | [Auth router](../backend/business-service/app/security/router.py) implements staff password login, OIDC, supplier password login, quotation magic login, password change and session/logout APIs. Staff and supplier sessions use different opaque token prefixes and identities. [JWT validation](../backend/business-service/app/security/jwt.py) separately validates signed claims. |
| Credentials and lifecycle | [Password helpers](../backend/business-service/app/security/passwords.py) use Argon2 and rehash accepted legacy credentials on login. Staff status and roles are read on persisted-session requests. Refresh rotation and OIDC account linking are already present in working-tree changes. Admin creation activates accounts immediately and update can replace credentials or set status. Supplier login and token resolution use the supplier login row; the directory status alone does not reliably revoke supplier credentials. |
| Permissions | [Page permissions](../frontend/src/lib/page-permissions.ts) use READ/WRITE and route keys. Empty maps preserve legacy access, and reports have an implicit read fallback. Backend handlers also use fixed roles and API scopes. Page permissions cannot serve as the sole transaction authorization mechanism. |
| Frontend | [Auth utilities](../frontend/src/lib/auth-utils.ts) store the authenticated user, select role landing routes and apply route/page guards. [App shell](../frontend/src/components/wms/app-shell.tsx) filters navigation. Existing routes remain available to legacy accounts. New role identifiers have no dashboard or legacy alias. |
| Audit | [Audit middleware](../backend/business-service/app/middleware/audit_log.py) asynchronously records actor, route, result and request ID in the [audit model](../backend/business-service/app/modules/admin/infrastructure/persistence/models.py). It can lose writes and has a header fallback for actor attribution. The admin audit API exposes reads, with no ordinary record edit/delete route. Delegated writes will need reliable audit persistence and old/new values. |
| Migration | Parsing the committed revision declarations found one head, `20261126_assembly_qc_checklist`, and no missing parent references. In the working tree, `20261210_staff_refresh` is the apparent tip, but `alembic heads` fails with `KeyError: '20261115_align_storage_and_receiving_tables'`. The pre-existing merge `f8c2452d24bd` references that missing parent. Bootstrap and existing accounts must be preserved. |
| Tests | Relevant suites include `test_health_and_security.py`, `test_staff_refresh.py`, `test_staff_oidc.py`, `test_grn_document_download_authorization.py` and frontend `auth.test.tsx`. Run isolated tests without an operational DB. Migration verification requires a repaired graph and disposable PostgreSQL. |

### Role transition

| Current | Proposed | Phase 1 treatment |
| --- | --- | --- |
| ADMIN, SUPER_ADMIN, SUPERUSER; ADMIN_OFFICER maps to ADMIN for staff sessions | SYSTEM_ADMIN, subject to explicit selection | Legacy identities keep their current access. No automatic mapping into the new policy. |
| No dedicated business administrator | HEAD_ADMIN | Reserved. Future provisioning through an authorized System Admin workflow. |
| SUPPLIER and supplier login identities | SUPPLIER_ADMIN or SUPPLIER_USER, following verified organization and ownership mapping | Legacy accounts retain their current behavior. No bulk promotion or identity duplication. |
| WAREHOUSE_MANAGER, GATE_SECURITY, GRN, ASSEMBLY_MANAGER and other operational roles | Existing role identifiers | Preserve. The initial delegation scope includes the four named roles already offered by user management. |

Before activation, reconcile supplier identities and primary ownership, identify named System Admin accounts, test recovery with a separate administrator, and plan targeted session revocation. Remove legacy compatibility only after replacement access is demonstrated. Phase 1 has no schema change to roll back.

## Phase plan

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Administrative hierarchy and RBAC foundation | Partial |
| 2 | Security foundation completion and System Admin portal restructuring | Partial |
| 3 | Head Admin role and portal | Pending |
| 4 | Delegated operational user management | Pending |
| 5 | Supplier Admin and supplier team management | Pending |
| 6 | Head Admin operational monitoring | Pending |
| 7 | Supplier end-to-end operational visibility | Pending |
| 8 | Security and complete regression validation | Pending |

## Phase 1 permission matrix

The matrix describes the reusable policy. The four new role identifiers are reserved and blocked at staff session issuance, refresh, authenticated API dependencies, and frontend protected routes. No Phase 1 API calls the policy to perform delegated writes.

| Actor | Directory visibility | Provision | Management, status, deactivation, revocation | Role assignment | Grant permissions |
| --- | --- | --- | --- | --- | --- |
| System Admin | All accounts | Head Admin | Head Admin | Initial Head Admin role at provisioning | Head Admin or another System Admin, within the approved scope |
| Head Admin | Authorized operational accounts, Supplier Admins and Supplier Users | Authorized operational accounts and the primary Supplier Admin after ownership verification | Authorized operational accounts and Supplier Admins | Between authorized operational roles | Managed accounts within approved business scope. Administrative pages excluded and supplier pages allowlisted |
| Supplier Admin | Same-organization Supplier Users | Same-organization Supplier Users | Same-organization Supplier Users | Initial Supplier User role at provisioning | Same-organization Supplier Users within the approved supplier page scope |
| Supplier User | No directory access | Denied | Denied | Denied | Denied |
| Legacy admin or alias | Existing legacy access | Existing generic operational/supplier creation | Existing legacy APIs, with reserved accounts protected | Generic API blocks assigning privileged roles | Existing legacy APIs, with self-grants blocked |

The policy consumes server-resolved account IDs, current roles, status, supplier IDs and a server-approved READ/WRITE ceiling. The API that eventually provisions a primary Supplier Admin must confirm eligibility and reserve the primary slot atomically. Every requested change must be checked independently, including grants bundled with creation. Supplier pages are permission keys only. Each operational API still needs its own supplier and action checks.

## Phase 1 checklist

The evidence shorthand below links to the exact artifacts. A test of policy behavior verifies that policy decision only. A dash in the manual column means there is no separate manual check for that row.

| Evidence | File |
| --- | --- |
| Policy | [administrative_policy.py](../backend/business-service/app/security/administrative_policy.py) |
| Admin API | [admin router.py](../backend/business-service/app/modules/admin/infrastructure/api/router.py) |
| Auth | [dependencies.py](../backend/business-service/app/security/dependencies.py), [security router.py](../backend/business-service/app/security/router.py) |
| UI | [auth-utils.ts](../frontend/src/lib/auth-utils.ts), [admin_.users.tsx](../frontend/src/routes/admin_.users.tsx) |
| Audit | [audit_log.py](../backend/business-service/app/middleware/audit_log.py), [audit models.py](../backend/business-service/app/modules/admin/infrastructure/persistence/models.py) |
| Backend tests | [test_administrative_policy.py](../backend/business-service/tests/test_administrative_policy.py) |
| Frontend tests | [auth.test.tsx](../frontend/tests/auth.test.tsx) |

### Discovery and impact

Each discovery item was inspected in source. The tests cited below cover the specified behaviors, not a full deployed-system review.

| ID | Requirement | Status | Files and source evidence | Test evidence | Manual validation or dependency |
| --- | --- | --- | --- | --- | --- |
| D01 | Identify user models and tables | Partial | Staff and supplier models in impact analysis | Staff SQLite tables exercised | Verify deployed schema |
| D02 | Identify staff and supplier authentication | Partial | Auth password, supplier and magic endpoints | Staff password login exercised | Exercise real supplier sign-in |
| D03 | Identify supplier account-to-organization relationship | Partial | SupplierUserModel FK and Admin API username link | Same-organization policy tests | Reconcile deployed identities |
| D04 | Identify role values and aliases | Partial | Auth resolvers, Admin API, frontend role utilities | Alias denial exercised | Inventory deployed roles |
| D05 | Identify permission definitions and assignment | Partial | Auth permissions, Admin API JSON grants | Ceiling and self-grant tests | Review deployment grants |
| D06 | Identify page READ and WRITE semantics | Partial | Frontend page-permissions.ts | Route guard and ceiling tests | Confirm role page access in browser |
| D07 | Identify backend authorization and direct role checks | Partial | Auth, admin, dock, gate, warehouse, storage, assembly, reporting and assistant | Representative dependency and Admin API tests | Run full route regression |
| D08 | Identify current Admin behavior | Partial | Admin API and bootstrap | Legacy admin route still works | Verify designated bootstrap operator |
| D09 | Identify implicit bypasses | Partial | require_permission, direct role checks, frontend hasRole | Mixed reserved and ADMIN roles denied | Review remaining legacy bypasses during cutover |
| D10 | Identify user create, update and deactivate APIs | Partial | Admin API POST and PATCH | Privileged mutations rejected | Run positive flow with disposable DB |
| D11 | Identify supplier management APIs | Partial | Admin API supplier listing and generic account creation | Supplier policy unit tests | Verify deployed supplier workflow |
| D12 | Identify JWT claims and generation | Partial | JWT validation, external claims, local opaque tokens and signed quotation link | Reserved role guard exercised with resolved claims | Verify deployed JWT issuer configuration |
| D13 | Identify active sessions, refresh and revocation | Verified | Auth and UserSessionModel | Rotation, replay, inactive and reserved-account denial | Targeted revocation plan before activation |
| D14 | Identify password and activation lifecycle | Partial | Password helpers, Auth, Admin API | Argon2 and legacy hashing tests | Existing activation is immediate. Verify reset and revoked-session behavior in staging |
| D15 | Identify Google and Microsoft SSO | Partial | OIDC provider routing and callback | Provider-binding and ID token tests | Live Google and Microsoft login unverified |
| D16 | Identify frontend auth and route guards | Partial | UI and root route guard | Frontend auth tests | Browser smoke test |
| D17 | Identify navigation and dashboard redirects | Partial | App shell, auth-utils.ts | Warehouse dashboard and reserved redirects | Sidebar smoke test |
| D18 | Identify audit and administrative recording | Partial | Audit and Admin API | Denied creation persisted in SQLite | Confirm retention and durability in deployment |
| D19 | Identify schema, bootstrap and migration graph | Blocked | Models, bootstrap, version scripts | `alembic heads` failed. Static revision comparison above | Recover missing revision provenance before migration |
| D20 | Identify authentication and authorization tests | Verified | Reviewed suites listed in test report | Suites executed below | Complete browser and PostgreSQL regression remains open |
| D21 | Identify branch and preserve working tree | Verified | Git status, HEAD and scoped diff | Git verification commands executed | Keep pre-existing work through rollout |
| D22 | Prepare impact and role mapping before edits | Partial | Impact analysis and transition table above | Findings corroborated by focused tests | Confirm administrative and supplier ownership with business owner |

### Implementation

| ID | Requirement | Status | Files and source evidence | Test evidence | Manual validation or dependency |
| --- | --- | --- | --- | --- | --- |
| R01 | Define four roles using existing naming conventions | Verified | Policy role enum | Backend and frontend reserved role tests | — |
| R02 | Deny new roles by default and preserve operational identifiers | Verified | Policy, Auth, UI | Reserved route denial and legacy access tests | Full operational route regression pending |
| R03 | System Admin can provision Head Admin | Verified | Policy CREATE | Provisioning matrix | Activate via dedicated workflow |
| R04 | System Admin can oversee the directory | Verified | Policy VIEW | Directory visibility unit test | Wire future directory endpoint |
| R05 | System Admin manages authorized system grants | Verified | Policy GRANT_PERMISSIONS | System peer audit page grant, explicit ceiling | Dedicated authorized workflow and review |
| R06 | Exclude routine operational provisioning for System Admin | Verified | Policy CREATE | System Admin to warehouse denied | Legacy compatibility is temporary |
| R07 | Separate emergency authorization and auditing | Deferred | Policy offers no emergency bypass | Ordinary creation denied | Define emergency workflow and durable audit |
| R08 | Head Admin manages authorized operational accounts | Verified | Policy CREATE, MANAGE and status actions | Provision and lifecycle matrix | Wiring remains future work |
| R09 | Head Admin can provision primary Supplier Admin | Partial | Policy requires confirmed primary slot and supplier ID | Missing eligibility denied, eligible creation allowed | Transactional ownership resolver is blocked |
| R10 | Head Admin can view supplier team users | Verified | Policy VIEW | Directory visibility unit test | Wire future filtered directory |
| R11 | Head Admin cannot create or manage System Admin | Verified | Policy CREATE and lifecycle actions | Provision and lifecycle matrices | — |
| R12 | Head Admin cannot create another Head Admin | Verified | Policy CREATE | Provisioning matrix | — |
| R13 | Head Admin cannot grant system-level permissions | Verified | Policy excludes admin page keys | Grant test with explicit admin-page ceiling still denied | Keep approved scope current when system capabilities expand |
| R14 | Head Admin gets no warehouse execution by inheritance | Verified | Auth and UI | Representative backend permission dependency and protected route tests | Full operational API coverage pending |
| R15 | Supplier Admin can manage same-supplier team members only | Verified | Policy scope check | Provision, visibility and lifecycle matrices | Resolve supplier ID from authoritative data |
| R16 | Supplier Admin cannot create staff or privileged users | Verified | Policy CREATE | Provisioning matrix | — |
| R17 | Supplier Admin cannot grant outside supplier scope | Verified | Policy allowlist and ceiling | Out-of-scope, missing grant and READ-to-WRITE denial tests | Review future supplier page catalog |
| R18 | Supplier User requires explicit supplier permissions | Partial | Policy restricts grantable scope. Role is reserved | Scope and reserved-role tests | Implement supplier permission enforcement with future workflow |
| R19 | Supplier User cannot administer another account | Verified | Policy excludes actor | View, grant and lifecycle tests | — |
| R20 | Deny self-privilege changes | Verified | Policy stable ID and Admin API current-account protection | Self-grant and same-account lifecycle tests | Legacy UI can show permission editor for current user |
| R21 | Reject unauthorized role assignment | Verified | Policy role allowlist, Admin API create and PATCH | Role policy and generic mutation tests | — |
| R22 | Reject unauthorized permission assignment | Verified | Policy server-supplied grant ceiling | Grant tests | Legacy grants still follow existing API authority until cutover |
| R23 | Prevent mutation of higher-privileged accounts | Verified | Policy target restrictions and Admin API reserved-target guard | Lifecycle and reserved-account PATCH tests | — |
| R24 | Prevent cross-supplier account access | Verified | Policy supplier equality | Cross-supplier provision and lifecycle tests | Validate actual relationship when wiring |
| R25 | Prevent manipulated request fields from granting privileges | Partial | Admin API server role validation, Policy trusted-input contract | Crafted role payload rejected | Adversarial integration tests for future DTOs |
| R26 | Block privileged generic user creation | Verified | Admin API assignable role set, UI filtering | Generic tests for new roles and legacy aliases | Check dropdown in browser |
| R27 | Prevent legacy aliases from adopting delegated authority | Verified | Policy exact role matching | Alias matrix | Retain legacy access during migration |
| R28 | Keep backend authoritative and defer delegated endpoints | Verified | Auth gates and existing router registrations | Admin and representative permission route denial | Future API wiring and authorization tests required |
| R29 | Reuse schema and avoid duplicated identities | Blocked | Existing models and graph analysis | No migration applied | Reconcile supplier login and directory rows before choosing one identity |
| R30 | Preserve credentials, user IDs and business relationships | Verified | Scoped diff contains no schema or data operations | Git verification, legacy staff login | Verify persistence across a future migration |
| R31 | Leave unclear owners and existing role assignments intact | Verified | No backfill, migration or new role alias | Git verification | Designate existing System Admins and primary Supplier Admin explicitly |
| R32 | Protect against administrative lockout during migration | Partial | Existing Admin authentication preserved, no account conversion | Existing admin access and refresh tests | Confirm separate recovery admin prior to cutover |
| R33 | Validate additive schema, migration and rollback | Blocked | No new migration. Current graph has a missing parent | Alembic failure and static graph analysis | Repair graph and run upgrade/downgrade against disposable PostgreSQL |
| R34 | Preserve status-aware staff login and refresh | Verified | Auth issuance, refresh and session resolution | SQLite login, deactivation, role change and refresh replay | — |
| R35 | Preserve supplier login and check revocation | Partial | Existing supplier login and opaque token lookup retained | Supplier scope unit tests | Legacy supplier status/session gap remains. Test with reconciled identities |
| R36 | Preserve JWT validation and avoid indefinite new privileged access | Partial | JWT validator retained, reserved roles denied when resolved | Mixed-role denial and staff access change tests | Verify external legacy claim revocation and TTL in deployment |
| R37 | Preserve passwords, login controls and SSO | Partial | Existing password, limiter and OIDC code retained | Argon2, legacy hashing, provider and token tests | Run live Microsoft/Google sign-in and lockout smoke tests |
| R38 | Preserve existing frontend roles and deny reserved protected routes | Verified | UI role checks, authenticated state and default routing | Frontend auth tests | Browser smoke test for each operational role |
| R39 | Keep new dashboards and incomplete privileged interfaces unavailable | Verified | Existing router and UI scoped diff | Reserved routes denied | No new portals or navigation added |
| R40 | Reuse audit recording and keep credentials out of records | Verified | Existing Audit middleware | Failed action persisted with verified actor, status and request ID. Password absent | Validate production log destination |
| R41 | Capture acting user, target, action, old/new values, time, outcome and correlation | Partial | Audit schema and middleware; no new delegated mutations | Failed creation test verifies actor, action, outcome and correlation | Future successful mutation must capture stable target and old/new role and permission values |
| R42 | No ordinary audit record edits or deletions | Partial | Admin API exposes audit reads | Audit insert exercised; no API mutation test | Verify retention and tamper protection before delegated writes |
| R43 | Preserve existing business workflows and enterprise-readiness changes | Partial | Scoped Git diff includes no operational handler edits | Focused backend and frontend regression | Full WMS workflows and deployment security remain unverified |

### Testing and delivery

| ID | Requirement | Status | Files and source evidence | Test evidence | Manual validation or dependency |
| --- | --- | --- | --- | --- | --- |
| T01 | Test backend authorization foundation and legacy aliases | Verified | Backend tests | Policy matrices, ceiling and alias tests pass | Does not establish future endpoint enforcement |
| T02 | Test existing APIs and forbidden routes | Verified | Backend tests | FastAPI route tests pass with simulated resolved identities | Complete per-route matrix in Phase 8 |
| T03 | Test operational login, deactivation and revocation | Partial | Backend tests and staff refresh suite | Disposable SQLite verifies status denial, reserved role denial and replay revocation | Verify supplier and external JWT revocation; staff reactivation currently needs session review |
| T04 | Test audit and security controls | Partial | Backend tests, health/security and OIDC suites | SQLite audit persistence, hash compatibility and OIDC unit tests | Live audit collector and identity providers unverified |
| T05 | Test migration account preservation | Blocked | Alembic graph analysis | No PostgreSQL migration tests run | Restore missing parent and use a disposable DB |
| T06 | Test frontend role and route compatibility | Verified | Frontend tests | Vitest run below | Browser navigation and edit form still need manual validation |
| T07 | Keep database tests isolated | Verified | Backend test engine settings | In-memory SQLite only. PostgreSQL integration skipped | No operational or production DDL/DML executed |
| T08 | Keep a dedicated eight-phase tracker and handoff | Implemented — Unverified | This document | — | Update after owner decisions and manual validation |
| T09 | Stop after Phase 1 and leave Git history intact | Verified | Git status and log | No commit or push | Phase 2 requires explicit start |

## Verification and handoff

| Category | Executed | Passed | Failed | Skipped |
| --- | --- | ---: | ---: | ---: |
| Backend tests | `python -m pytest -q -p no:cacheprovider tests/test_administrative_policy.py tests/test_health_and_security.py tests/test_staff_refresh.py tests/test_staff_oidc.py tests/test_grn_document_download_authorization.py` | 61 | 0 | 1 |
| Frontend unit tests | `npm.cmd test` in `frontend` | 13 | 0 | 0 |
| Migration and PostgreSQL | `python -m alembic heads` failed before connecting to a database. The isolated GRN PostgreSQL test was skipped because no disposable instance was available. | — | — | — |
| Manual browser and live SSO | Pending | — | — | — |

Backend tests combined pure policy unit tests, FastAPI dependency and route tests with simulated resolved identities, and SQLite integration for staff authentication, refresh and audit persistence. The initial frontend run failed because the Node test fixture lacked `window.location`. The auth test supplies a location and restores the fixture after each test. The subsequent full Vitest run passed.

The repository-wide `tsc --noEmit --pretty false` check exited with code 2 and reported 55 errors, all outside the frontend source files changed in Phase 1. The affected areas include journey components, the app shell and the API client. Full type-check validation remains open.

### Files changed in Phase 1

| File | Change |
| --- | --- |
| [backend/business-service/app/security/administrative_policy.py](../backend/business-service/app/security/administrative_policy.py) | Added role definitions, target scope, account actions and grant ceilings. |
| [backend/business-service/app/security/dependencies.py](../backend/business-service/app/security/dependencies.py) | Blocked reserved roles in both authentication dependencies. |
| [backend/business-service/app/security/router.py](../backend/business-service/app/security/router.py) | Blocked staff session issuance and refresh for reserved roles. |
| [backend/business-service/app/modules/admin/infrastructure/api/router.py](../backend/business-service/app/modules/admin/infrastructure/api/router.py) | Protected generic create and update against privileged assignment, reserved target mutations and self-privilege changes. |
| [backend/business-service/tests/test_administrative_policy.py](../backend/business-service/tests/test_administrative_policy.py) | Added policy, HTTP, staff session and audit tests. |
| [frontend/src/lib/auth-utils.ts](../frontend/src/lib/auth-utils.ts) | Denied protected routing and legacy admin inheritance for reserved roles. |
| [frontend/src/routes/admin_.users.tsx](../frontend/src/routes/admin_.users.tsx) | Removed privileged roles from new assignments while retaining display of current roles. |
| [frontend/tests/auth.test.tsx](../frontend/tests/auth.test.tsx) | Added role transition and protected-route cases. |
| [docs/ADMINISTRATIVE_HIERARCHY_TRACKER.md](ADMINISTRATIVE_HIERARCHY_TRACKER.md) | Added the impact analysis, checklist, verification and handoff. |

### Manual validation on a disposable environment

1. With a legacy admin fixture, open Administration, Users and Audit Log. Confirm the current admin remains visible and the create form only offers operational and legacy supplier roles. Submit a reserved or legacy privileged role directly to the create API and confirm HTTP 422. Confirm the denied action appears in Audit Log with the acting admin and a request ID.
2. Sign in with existing Warehouse Manager, Gate Security, GRN and Assembly Manager fixtures. Confirm their designated landing page and navigation and exercise existing read/write access with synthetic data. Open an admin URL from each account and confirm it is denied.
3. With an isolated staff fixture, obtain a session, deactivate the account, then check that the existing token and refresh credential are rejected. Repeat with a disposable fixture changed directly to a reserved role. Restore by issuing credentials to a separate authorized fixture after correcting the test account.
4. Exercise supplier login and review supplier and staff logout, password reset and session expiry. Run Google and Microsoft sign-in against designated test accounts if those providers are configured. Recheck disabled-account handling after supplier identity reconciliation.
5. After restoring the migration graph, rehearse upgrade and downgrade on disposable PostgreSQL. Compare account IDs, password hashes, roles, permissions and supplier links before and after. Verify that at least one independently controlled administrator can sign in before retiring legacy privileges.

### Phase 2 readiness

The policy and transitional enforcement are ready for Phase 2 design review. Enabling the new roles or cutting over the admin portal is blocked on naming the System Admin owners and recovery path, reconciling supplier account ownership, and repairing the working-tree migration graph. A future rollout must decide how to persist delegated changes with stable actor and target identifiers, auditable permission before/after values and reliable session revocation. Until then, legacy admin bypasses and the legacy supplier deactivation gap remain in scope for subsequent phases.

## Phase 2 security foundation and System Admin implementation

Baseline: `Version-1` at `e49aa0d`, with Phase 1 and enterprise-readiness changes already in the working tree. The Phase 1 findings above are preserved as historical evidence.

### Blockers and decisions

| Item | Status | Evidence and required resolution |
| --- | --- | --- |
| Recover authentic Alembic revision | Verified | Recovered `20261115_align_storage_and_receiving_tables` from `74dfa664ac92abd7d29d82debbbc695699ea9bb2`, reachable from `origin/main` and `origin/prod`. The restored file and commit blob both hash to `74370daef1ac8f2968e3f8631361fe11af608b01`. `alembic heads` reports `20261210_staff_refresh`; dependencies and version stamps were untouched. |
| Upgrade to the recovered head | Verified | Disposable PostgreSQL completed a fresh upgrade and a second upgrade from `20261126_assembly_qc_checklist` to head. A synthetic staff account's full row was identical before and after the second upgrade. Neither test connected to an operational database. |
| Validate ORM compatibility | Blocked | Registered missing companion and shared ORM models, which allowed the schema comparison to run. `alembic check` reported pending operations, including legacy table removals and warehouse index and constraint differences. The authentic alignment migration has a no-op downgrade and conditionally recreates empty tables. A validated rollout needs schema-drift triage and a preservation rehearsal with representative populated tables. |
| Select System Admin and recovery owner | Blocked | The role in seed code and the older canonical-role migration describe legacy behavior. Neither establishes who owns a deployed identity. Obtain explicit authorization identifying a persisted account by ID or employee ID, an independent recovery owner, and the target environment. |
| Preserve legitimate legacy Admin access | Partial | Existing Admin behavior remains available to established operators. Generic creation and update still cannot assign new privileged roles or mutate reserved accounts. Legacy Admin retains historical operational authority and cannot be treated as a System Admin alias at cutover. |
| Restrict or invalidate persisted sessions | Verified | Existing role, status, password and page permission mutations through Admin PATCH invalidate staff and linked supplier sessions. Supplier password changes revoke supplier sessions. Revoked/expired persisted credentials cannot use the mirrored token path. Staff refresh continues checking the active session and role. |
| Resolve supplier deactivation | Verified | Supplier organization eligibility and linked-directory status are checked during token resolution and credential issuance. Existing `Pending` suppliers remain eligible because the original database migration uses that default, and it has historically supported supplier logins and quotation links. Deactivation through the existing directory revokes supplier access and reactivation requires a fresh login. The existing username association remains a compatibility lookup. |
| Reconcile staff and supplier identities | Partial | Staff directory and supplier login retain their existing primary keys. The source supports an exact supplier-login username association and an organization foreign key. For the consolidated view, show supplier-only accounts and flag ambiguous or missing links for review. Verify ownership before introducing a stable association. The current supplier login table has a unique constraint on supplier ID, so it cannot represent a supplier team yet. |
| Activate System Admin | Blocked | Authorized ownership and a recovery path are required. `SYSTEM_ADMIN` remains rejected by the Phase 1 guards at sign-in, refresh and protected routes. |
| System Admin dashboard, directory, sessions, audit, health and configuration | Blocked | Existing Admin pages and endpoints remain available under legacy authorization. Moving them to the reserved role depends on activation and least-privilege route verification. No additional metrics or navigation are displayed. |
| Provision Head Admin | Blocked | Phase 1 policy allows authorized System Admin provisioning. A live endpoint depends on account owner authorization, a verified migration plan, persisted creator attribution, secure onboarding and a reliable audit write. A provisioned Head Admin must remain unable to sign in until its workspace is released. |
| Administrative audit details | Partial | The existing audit middleware records stable target ID and a successful access-revocation action for Admin PATCH, and a password-change action for supplier resets. The audit model still lacks before/after values and guaranteed delivery. Implement both before delegated administrative writes. |

### Authorization and portal review

| Area | Existing scope and cutover requirement |
| --- | --- |
| Backend authorization | [dependencies.py](../backend/business-service/app/security/dependencies.py) maps staff aliases and gives broad access to legacy ADMIN and some operational roles in `require_permission`. The [Admin router](../backend/business-service/app/modules/admin/infrastructure/api/router.py) has its own legacy admin allowlist. Bootstrap and signed-claim handling have separate paths. A dedicated System Admin gate must resolve its authority from the approved persisted identity. |
| Direct business role checks | Dock, gate, storage, inventory, warehouse locations, assembly requisitions and assembly handlers contain independent legacy ADMIN checks. Operational authorization must continue to use these existing gates during transition. Prove the new role receives no access across each transaction family before activation. |
| Reports, assistant and files | [Reports](../backend/business-service/app/modules/reporting/router.py) and [journey reporting](../backend/business-service/app/modules/reporting/journeys.py) accept legacy admin access. Assistant has its own role policy and data retrieval checks. [GRN documents](../backend/business-service/app/modules/receiving/infrastructure/api/router.py) use verified persisted sessions plus document scope checks. None of these would carry System Admin authority by default. |
| Frontend navigation and route guards | [auth-utils.ts](../frontend/src/lib/auth-utils.ts) grants legacy admin role inheritance, while the app shell, page permissions, assistant and various business routes apply direct legacy role checks. Keep the reserved-role gate until all new direct routes and navigation can be checked with a real System Admin session. |
| Dashboard and audit | Current overview mixes business and account metrics. User totals and status are backed by `user_account`, but a consolidated total also needs supplier-only identities and deduplication. Use `user_session` for active session counts and `system_audit_log` for recorded events once authorized. The lockout counter resets, so it is unsuitable as a historic failed-login metric. Health data is available from app health endpoints. |
| Users and assembly units | The Users page includes account governance and routine operational user creation. Account directory and Head Admin management belong in System Admin. Routine staff and supplier creation, and assembly-unit administration, belong in the future business workspace. Keep existing workflows available during transition. |
| Suppliers and Operations | These pages expose supplier management and business monitoring. Preserve their current routes until a scoped Head Admin replacement is available. |
| System configuration and session controls | Expose only verified non-secret configuration and authorized session actions. Existing self-session APIs do not implement system-wide recovery. Dashboard entries remain pending until their backend scope is defined and tested. |

### Effective permission matrix and account transition

| Actor | System workspace | Privileged provisioning | Operational transactions |
| --- | --- | --- | --- |
| Legacy Admin and current recognized aliases | Existing mixed Admin workspace | Generic privileged creation and reserved-account changes denied | Existing legacy behavior retained |
| SYSTEM_ADMIN | Reserved. Future dedicated workspace, directory and security tools | Policy permits Head Admin only. No live endpoint | No implicit operational authority |
| HEAD_ADMIN | Reserved | No System Admin or Head Admin provisioning | No implicit operational authority |
| Operational staff | Existing role-scoped pages | Denied | Existing role-scoped behavior |
| Supplier accounts | Existing supplier access while eligible and active | Denied | Existing supplier scope. Revoked access requires new sign-in |

The transition should update the explicitly authorized existing account in place, retain its ID, hash, external identity link and business relationships, and revoke all sessions in the same transaction. Keep a separate tested recovery account during rollout. Verify the selected account can sign in to its dedicated workspace while operational and legacy routes enforce their own scope. Preserve earlier audit history and append an attributable transition event. Only retire legacy privileges after the replacement and recovery paths pass verification.

### Phase 2 file changes

| File | Change |
| --- | --- |
| [alembic/versions/20261115_align_storage_and_receiving_tables.py](../backend/business-service/alembic/versions/20261115_align_storage_and_receiving_tables.py) | Restored authentic historical migration. |
| [alembic/env.py](../backend/business-service/alembic/env.py) | Registered missing ORM metadata for migration comparisons. |
| [security/account_sessions.py](../backend/business-service/app/security/account_sessions.py) | Shared session state, revocation, and supplier eligibility checks. |
| [security/dependencies.py](../backend/business-service/app/security/dependencies.py) | Enforced session account type, legacy fallback boundary, and supplier eligibility. |
| [security/router.py](../backend/business-service/app/security/router.py) | Serialized sign-in against account mutations, checked supplier and quotation organization scope, and invalidated supplier sessions on password change. |
| [admin API router.py](../backend/business-service/app/modules/admin/infrastructure/api/router.py) | Revoked affected sessions on access-sensitive updates and recorded audit target and action. |
| [middleware/audit_log.py](../backend/business-service/app/middleware/audit_log.py) | Reused audit fields for route-authoritative target IDs and action names. |
| [tests/test_account_session_revocation.py](../backend/business-service/tests/test_account_session_revocation.py) | Added isolated staff and supplier session integration tests. |
| [docs/ADMINISTRATIVE_HIERARCHY_TRACKER.md](ADMINISTRATIVE_HIERARCHY_TRACKER.md) | Preserved Phase 1 history and recorded Phase 2 findings and verification. |

### Verification and manual handoff

The existing endpoints changed by Phase 2 are `PATCH /api/v1/admin/users/{user_id}` and the staff login, staff OIDC callback, supplier login, quotation magic login and supplier password-change handlers under `/api/v1/auth`. Token checks also apply wherever the existing authentication dependencies resolve a session. No endpoint was added.

| Check | Execution and outcome |
| --- | --- |
| Backend regression | `python -m pytest -q -p no:cacheprovider tests/test_account_session_revocation.py tests/test_administrative_policy.py tests/test_health_and_security.py tests/test_staff_refresh.py tests/test_staff_oidc.py tests/test_grn_document_download_authorization.py tests/test_stock_adjustment_validation.py` ran against isolated SQLite fixtures and a newly initialized local PostgreSQL cluster for GRN document integration. **89 passed, 0 failed, 0 skipped.** The first PostgreSQL run exposed the historic `Pending` supplier default. After preserving eligibility for that status, GRN authorization passed. |
| Frontend regression | `npm.cmd test` in `frontend`. **13 passed, 0 failed, 0 skipped.** |
| TypeScript baseline | Compiled a read-only source overlay reverting the two Phase 1 frontend source edits while keeping all unrelated working-tree changes. Compared TypeScript diagnostics by file, code, and message. Both sets contained the same 55 errors. Phase 2 changed no frontend files. |
| Migration graph and upgrades | `python -m alembic heads`, `branches`, `upgrade 20261126_assembly_qc_checklist`, `upgrade head` and `current` succeeded. Fresh and incremental upgrades ran only on disposable PostgreSQL. The serialized values of one synthetic existing staff row were identical before and after the upgrade. |
| Schema comparison | `python -m alembic check` completed comparison and reported pending changes. Its log contained 422 detection messages, including sequence recognition. This is a diagnostic count, not a count of proposed schema changes. No generated DDL was applied. |
| Browser and activation tests | Unexecuted. The default browser target is deployed Azure, and authorized System Admin activation and a local end-to-end environment remain pending. |

For a manual check in a disposable environment, sign in with an existing supplier and capture its current session in the browser. Deactivate its linked directory account and confirm both sign-in and the current session are refused. Reactivate it, verify the old session is still refused, then sign in with a fresh session. For staff, edit another test account's page permissions and confirm both the old access and refresh tokens are rejected. Sign in again and confirm the new grants. Confirm the admin audit entry includes the target ID and an access-revocation action without credential values.

Before owner activation, add separate authorization tests for the dedicated System Admin routes, Head Admin provisioning, and every listed operational transaction family. Review registered TypeScript errors and run authenticated browser smoke tests against disposable infrastructure. The default Playwright configuration targets a deployed Azure application and was excluded from Phase 2 testing.

## Phase 2 continuation

Baseline remains `Version-1` at `e49aa0d`. The sections above record the earlier checkpoints. This continuation enables the System Admin workflow for an explicitly converted staff account. Operational conversion is pending authorization.

### Schema drift and migration

The [schema drift inventory](administrative-hierarchy-schema-drift.csv) records all 437 comparisons returned by Alembic against a freshly migrated PostgreSQL database, including the expected and reflected definitions, candidate migration references and disposition. References are literal object or table matches in the revision graph and may identify more than one historical change.

| Classification | Count | Disposition |
| --- | ---: | --- |
| Critical activation blockers in the residual drift | 0 | The administrative account, session, directory and audit paths executed successfully on the migrated schema. |
| Relevant but non-blocking | 27 | Account and token uniqueness is already enforced by migrated unique constraints. ORM suggestions model some equivalent uniqueness as unique indexes. Keep the existing indexes and constraints. JSONB page permissions, existing timestamp definitions, supplier index naming and quotation link foreign-key differences remain documented. |
| Intentional legacy compatibility | 1 | Existing PostgreSQL requires `supplier.supplier_code` while the ORM permits null. Legacy supplier creation already supplies a code. The System Admin directory reads existing suppliers. |
| Requires business approval | 6 | PostgreSQL-only tables have data and ownership implications. Retain them pending an explicit review. |
| Unrelated existing drift | 403 | Defer operational table, index, constraint and type differences without applying generated DDL. |

Migration [20261211_system_admin_scope](../backend/business-service/alembic/versions/20261211_system_admin_scope.py) adds nullable staff creator and recovery-account foreign keys and nullable audit details. It preserves current account values and historical audit rows. The downgrade refuses to drop metadata after it is used. Recover access through the CLI and keep audit history in place.

### Effective access and workspace

| Actor | Administrative access | Operational access |
| --- | --- | --- |
| Converted SYSTEM_ADMIN | Dedicated `/admin` workspace, consolidated directory, security audit, pending Head Admin provisioning, configuration and health, and revocation of own or Head Admin staff sessions | Denied. The access credential is scoped at the middleware and persisted-token resolver boundaries. |
| Existing legacy Admin and aliases | Existing mixed Admin workspace. Privileged provisioning and mutations of reserved accounts denied. A designated recovery account is protected against generic deactivation, role, permission, credential and identity changes. | Existing access retained during transition. |
| Pending HEAD_ADMIN | Visible in System Admin directory, with creator and time. Login blocked. | Denied. |
| Existing operational staff and suppliers | No System Admin access or provisioning | Existing roles and supplier scope retained. |

The System Admin dashboard displays counts derived from the staff and supplier directory and the session table. The directory joins exact existing supplier usernames only where the staff directory already has the supplier role, and includes supplier-only login rows. It omits passwords, token hashes, and secrets. Unavailable creator or last-login values are displayed as unavailable. The Roles and Permissions view shows actual policy decisions. Audit and session views show the latest 100 records or active sessions. System Health checks database reachability. System Configuration shows authentication and refresh configuration flags without displaying provider credentials. Historical failed-login totals, full metrics, broader session control and a UI for recovery are deferred.

The new API routes are `GET /api/v1/system-admin/workspace`, `POST /api/v1/system-admin/head-admins` and `POST /api/v1/system-admin/sessions/{session_id}/revoke`. Existing staff login, OIDC completion and refresh issue scope-bound credentials for the converted role. Existing logout revokes its own session. Generic Admin PATCH protects designated recovery accounts. The underlying business routes and legacy layouts remain available for existing authorized users. Operational monitoring, suppliers, assembly unit administration and staff creation are candidates for transfer to Head Admin rather than the System Admin workspace.

Provisioning validates the login and email, forces `HEAD_ADMIN` server-side, and initializes an unrecoverable random password hash with the account inactive. The response returns a pending state and never returns a password. Secure Head Admin credential enrollment and login are Phase 3 dependencies. Successful provisioning and its audit record commit together. Rejected provisioning attempts are audited without request bodies. The current successful audit writes include actor, target, authorization/action details and outcome.

### Account authorization, activation and recovery

1. Identify the target existing Admin and a **different** active recovery administrator by persisted `user_account.id` UUID. Record their usernames or employee IDs for operator cross-checking, the intended database host and database name, and the approval ticket or equivalent authorization reference. Verify both can sign in and that they are independently controlled. Confirm any external authentication identities are mapped to the corresponding staff account before revoking legacy privileges.
2. Have the authorized deployment operator review the migration and apply it using the deployment's approved procedure. Confirm the application and database are at the compatible revision and take the usual recovery backup. Verify the connection target independently. The commands below are templates. Do not put database credentials in the authorization reference.
3. Run from `backend/business-service` with the approved environment configuration and its Python virtual environment.

```powershell
python -m app.security.system_admin_transition activate --account-id <TARGET_UUID> --recovery-account-id <RECOVERY_UUID> --expected-host <CONFIGURED_HOST> --expected-database <DATABASE_NAME> --authorization-ref <APPROVAL_REFERENCE>
```

4. Sign in with the same staff credentials, verify the dedicated dashboard and directory, verify the old session was revoked, and check that operational URLs lead back to the System Admin workspace. Verify the recovery operator can still sign in separately. Conversion preserves the same UUID and password hash and records the previous role and recovery account with the approval reference.
5. If recovery is required, use the same target and recovery account and a newly authorized recovery reference. The CLI restores the exact previous legacy role from the audit record, revokes privileged sessions, and appends a recovery event.

```powershell
python -m app.security.system_admin_transition recover --account-id <TARGET_UUID> --recovery-account-id <RECOVERY_UUID> --expected-host <CONFIGURED_HOST> --expected-database <DATABASE_NAME> --authorization-ref <RECOVERY_APPROVAL_REFERENCE>
```

Legacy compatibility is limited to existing legacy admin-role accounts. The generic API cannot create new privileged accounts. Keep the designated recovery admin while the new workspace and future Head Admin responsibilities are verified. After transfer, inventory and retire unneeded legacy role assignments through an approved migration. A recovery replacement or retirement plan needs an independently verified replacement authority before removing the current recovery owner.

### Changed files in this continuation

- [Migration](../backend/business-service/alembic/versions/20261211_system_admin_scope.py), [staff model](../backend/business-service/app/modules/warehouse/infrastructure/persistence/models.py), [audit model](../backend/business-service/app/modules/admin/infrastructure/persistence/models.py).
- [Activation and recovery CLI](../backend/business-service/app/security/system_admin_transition.py), [credential scope](../backend/business-service/app/security/system_admin_scope.py), [authentication resolver](../backend/business-service/app/security/dependencies.py), [staff authentication router](../backend/business-service/app/security/router.py).
- [System Admin API](../backend/business-service/app/modules/admin/infrastructure/api/system_admin.py), [legacy Admin API](../backend/business-service/app/modules/admin/infrastructure/api/router.py), [authentication middleware](../backend/business-service/app/middleware/auth_enforcement.py), [audit middleware](../backend/business-service/app/middleware/audit_log.py), [application registration](../backend/business-service/app/main.py).
- [System Admin workspace](../frontend/src/components/admin/system-admin-workspace.tsx), [Admin route](../frontend/src/routes/admin.tsx), [shared app shell](../frontend/src/components/wms/app-shell.tsx), [frontend auth and route guards](../frontend/src/lib/auth-utils.ts), [API client](../frontend/src/lib/api-client.ts).
- [PostgreSQL integration test](../backend/business-service/tests/test_system_admin_postgres.py), [frontend auth test](../frontend/tests/auth.test.tsx), [schema drift inventory](administrative-hierarchy-schema-drift.csv), and this tracker.

### Validation and Phase 3 handoff

The backend command was `python -m pytest -q -p no:cacheprovider tests/test_system_admin_postgres.py tests/test_account_session_revocation.py tests/test_administrative_policy.py tests/test_health_and_security.py tests/test_staff_refresh.py tests/test_staff_oidc.py tests/test_grn_document_download_authorization.py tests/test_stock_adjustment_validation.py`. It used separate, freshly initialized PostgreSQL databases for administrative and GRN tests, plus the existing isolated SQLite tests.

| Check | Result |
| --- | --- |
| Backend suite | 90 passed, 0 failed, 0 skipped. Included converted staff sign-in, original password hash and UUID, access and refresh revocation, legacy and operational denials, operational and supplier sign-in, pending provisioning, audit records, designated recovery protection, scoped session revocation and account recovery. |
| Vitest | `npm.cmd test` passed 14 tests, 0 failed, 0 skipped. Covered scoped System Admin redirects and denials alongside existing routes. |
| TypeScript | `tsc --noEmit --pretty false` still reports the 55 baseline diagnostics. The new workspace and changed authentication and Admin route files produced no diagnostics. |
| PostgreSQL | Both isolated databases upgraded to `20261211_system_admin_scope`. The lifecycle and GRN integration tests passed. The CLI activation and recovery commands were run with synthetic UUIDs and checked the configured host and actual database name. |

### Head Admin provisioning and assembly responsibilities

- Head Admin User Management offers Warehouse Manager, Gate Security, GRN / Receiving, Dispatch Operator and Site Manager. The dedicated Create Supplier Admin action handles primary supplier provisioning. Existing delegated and historical accounts remain visible in the directories.
- The account API rejects Assembly Manager, Quality Inspector and Site Engineer creation. Head Admin cannot create or edit assembly units or assign an assembly unit through account provisioning. Projects & Assembly displays existing units and production data in read-only views. Prompt 3 will add project and unit creation and Site Engineer assignments for Site Manager.
- Site Manager continues using the existing assembly and quality inspection workflows. The QC endpoints and role definitions used by existing records remain in place.
- In the local PostgreSQL demo database `ams_business`, `quality-inspector` was deactivated and an audit event was appended. The earlier `prompt1-quality-6456653` verification account was already inactive. Both had zero active sessions after verification and no matching Assembly Manager accounts were present.
- Verification passed with 61 targeted backend authorization tests and 15 frontend tests. Git diff review and whitespace checks passed. The Playwright dropdown check stopped at the health check because port 8001 refused connections, and the frontend on port 5174 also refused connections. Live dropdown rendering remains unverified.

### Head Admin module navigation and read-only reporting (December 14, 2026)

- Head Admin sidebar and dashboard shortcuts now share one tab map. Operator URLs were returning to the dashboard because the global Head Admin route guard only admits `/head-admin`.
- DG & AE Tracking uses stock by batch and location, putaway, issues, production orders and finished-goods records. Inbound & Receiving includes gate, ASN journey, dock and receipt records. Warehouse & Inventory adds requests, picking and issues. Projects & Assembly displays production and requisitions. Quality Management shows inspections, receiving quality and damage claims. Finished Goods & Dispatch uses finished-goods, dispatch and pickup records. Reports & Analytics reuses the existing filters, record details and CSV exports. Supplier Monitoring reuses the read-only supplier directory and profile.
- Operational Activity reads posted goods receipts, completed putaways, material issues, recorded quality inspections and dispatch exits. Technical audit responses and operational mutations are blocked for the Head Admin credential. Existing staff and supplier account administration remains available under User Management.
- Prompt 2 owns package and parent/child QR linkage. Prompt 3 owns project and unit management, engineer assignments and intermediate QC. The current pages label those integration dependencies.
- Vitest passed 15 tests. The targeted backend suite passed 61 tests, including persisted Head Admin reporting scope and the business transaction feed. The Playwright navigation smoke check stopped before login because the requested backend on port 8001 refused connections. Port 5174 also refused connections. The check covers each sidebar item, live reads, refresh, direct access, empty results and absence of operational write controls when those instances are available.

### Earlier Head Admin business control centre correction (December 14, 2026)

- Removed the Head Admin dependency on technical API audit/request monitoring from the Facility Monitoring route. Head Admin now loads business overview data without requesting technical audit pages; System Admin retains the technical monitoring branch.
- Reorganized Head Admin navigation labels around User Management, DG & AE Tracking, Supplier Monitoring, Inbound & Receiving, Warehouse & Inventory, Projects & Assembly, Quality Management, Finished Goods & Dispatch, Reports & Analytics, and Operational Activity, reusing existing authorized operational routes.
- Dashboard workspace cards now use business terminology and existing database-backed overview metrics. DG/AE package lifecycle traceability and planned 138-set progress remain Prompt 2/3 integration dependencies; no package records or progress values were fabricated.
- Frontend validation: Vitest 3 files / 15 tests passed. Targeted ESLint completed with 0 errors and 3 warnings.

Phase 3 can build on the pending Head Admin account and its scoped policy. Activation and secure credential enrollment are still required before Head Admin login. Operational System Admin conversion remains pending the identified owner and recovery administrator, approved environment and authorization reference. No real account was converted and no operational or Azure database was migrated.

### Prompt 3 — Site Manager and project-based Site Engineer hierarchy (December 14, 2026)

- Added `AssemblyProjectModel`, optional project ownership for assembly units, and persistent Site Engineer-to-unit assignments. New units are created only under a selected project. Existing units with no project remain unlinked until a Site Manager explicitly assigns them; no historical unit or assembly record was reassigned automatically.
- Site Manager APIs support project and unit creation/editing, active Site Engineer provisioning, assignment to multiple active project units, account editing/status changes, and session revocation when credentials, account status, or assignments change. Head Admin and System Admin have read-only project/unit/engineer visibility; Head Admin cannot manage projects, units, or assignments. Legacy assembly-unit write routes are blocked.
- Site Engineer login resolves active assignments from the database on each request. Assembly orders, requisitions, QC/finished-goods workflows, dispatch requests, and reports are scoped to assigned units. Removing an assignment revokes sessions, and subsequent authorization checks load the new assignment set. Site Managers retain facility-wide assembly access.
- Added dedicated Site Manager and Site Engineer routes, role-specific navigation and default destinations, multi-unit selection for requisitions, and central directory assignment summaries. Existing assembly and QC workflows remain in use; project-specific reporting and end-to-end assembly lifecycle details will expand with the relevant later module prompts.
- Before migration, backed up the verified local PostgreSQL database to `backend/business-service/backups/ams_business-pre-site-hierarchy-20261214.dump`. Confirmed `ENVIRONMENT=local`, host `127.0.0.1`, port `5432`, database `ams_business`, and connected server identity. Applied Alembic through `site_hierarchy_20261214`; existing account count (7) and assembly-unit count (2) were unchanged. Both existing units remain unassigned to a project; no project or engineer-assignment rows were fabricated.
- Backend verification: Python compilation succeeded; site-hierarchy authorization/scoping and administrative policy tests passed (58). Frontend auth tests passed (10), and targeted ESLint reported zero errors (six warnings in touched files). The client bundle compiled, but the full Vite/Nitro production build stopped in Nitro file tracing with Windows `EPERM` resolving `C:\Users\pavan`. The user-managed frontend and backend returned HTTP 200 on ports 5173 and 8000. Browser verification remains blocked: Playwright is installed but its Chromium executable is absent, and no authenticated Site Manager/Engineer browser session was available. No application process was started or restarted.

## 2026-12-14 · Prompt 2 Material Master and QR foundation

- The supplier Material Master now registers physical DG Sets and Acoustic Enclosures from fixed templates. Each type has its own configurable target and sequence. Both targets start at 138. Both BOMs contain the exact 12 catalogue names as provisional choices with no assigned quantities, units, tracking modes, or confirmed type allocation. Registration confirms the applicable rows and their quantities. Additional components are specific to the package.
- Reused PostgreSQL `material` and `supplier_material_link`. Revision `20261214_material_packages` adds `material_package_template`, `material_component_catalogue`, `material_package_bom`, `material_package`, and `material_package_qr`. The package has a composite foreign key to the existing supplier/material link. The registry ties the original Parent QR and each Child QR to that package, with unique payload hashes and positions. Parent images are stored with the package and served through an authorized endpoint. Registration commits the material, ownership, image and QR identities in one transaction. The existing catalogue exposes a composition snapshot with separate component references.
- Pillow validates the original PNG/JPEG file and OpenCV detects and decodes the supplier's QR. The frontend uses `qrcode` to render labels from stored text. Individual tracking creates one QR per item, and batch tracking creates one QR with its quantity and unit. The reusable lookup resolves exact Parent and Child values. Reprints and downloads read the stored identities.
- The supplier page includes counts, filters, QR lookup, registration, note edits, label previews, PNG downloads, bulk label sheets and print actions. Head Admin can read the same records from the existing DG & AE Tracking page. Supplier READ users can search and open records. Supplier writes require Material Master WRITE and the supplier's own organization. Legacy edit and delete routes reject protected package identities. Legacy catalogue records remain accessible.
- Local validation used the existing ports 5173 and 8000 and verified PostgreSQL `ams_business` on loopback. The pre-migration backup is `backend/business-service/backups/warehub-ams_business-before-material-packages-20261214-104450.dump`. The archive catalogue and workspace copy hash were checked. Alembic reports the new revision as head.
- Verification: 66 targeted backend tests passed. They covered image validation, duplicate QR rejection, supplier and Head Admin scope, foreign-key-backed lookup, no inventory writes and rollback after a simulated child insert failure. The Chromium E2E passed on the actual frontend and backend. It registered DG and AE fixtures, loaded the legacy fixture, resolved both directions, decoded an individual PNG and all three print-ready label images with jsQR, checked identity stability after printing, and received one 201 and one 409 for concurrent duplicate requests. It also verified the Supplier User READ and Head Admin browser views and the READ user's API denial. No physical printer was used.
- All browser test packages, supplier fixtures and logins were removed. The real account and supplier counts matched the pre-migration archive, and the material and inventory record counts were unchanged. This database contained no pre-existing material records, so legacy access was verified against disposable data. Allocation is monotonic, so the removed fixtures consumed some test codes. The local next numbers are DG-007 and AE-004. The TypeScript check still reports 44 existing errors outside the affected Material Master files.
- Pending client confirmation: final DG and AE BOM allocation, units, tracking modes and quantities. ASN and later operational stages still need to consume this QR foundation after manual verification.

## 2026-12-14 · Single material QR through receipt and storage

- Removed the GRN label generation step. The wizard now posts from Documents after QC, batch accounting, and the saved ASN attachment. Older step-6 links open Documents. GRN lookup and label history use the original Material Master payloads or saved historical payloads.
- Stopped creation of new GRN batch, material, damage, and legacy receiving handling-unit QRs. The legacy handling-unit route returns existing labels. The legacy damage route still records damage lots while returning only saved labels. Posting and QC continue to record lots, claim information, and receipt quantities. Location QR generation, historical QR tables, and distinct gate-pass, transport, and finished-goods identities remain in place.
- Alembic revision `20261214_single_material_qr` adds two nullable references. The posted GRN line links to its existing supplier package with a unique foreign key. A putaway movement references the exact stored QR that was scanned. The package must match the supplier and ASN line and can be posted once. No historical rows were rewritten by the migration. Verified the local database on loopback and saved the pre-migration archive at `backend/business-service/backups/warehub-ams_business-before-single-qr-20261214-110727.dump`.
- Warehouse lookup resolves the Parent or Child QR to the exact posted package and lot. Putaway records the scanned identity and destination bin. Transfers and takeaway resolve the same registered package. These flows move the entire package as one stock unit. A scanned child is evidence of that package identity and does not represent an independent component stock movement. Use storage capacity configured for the package's UOM.
- Verification: 67 targeted backend tests passed, including the PostgreSQL rollback integration test for QC, lot accounting, historical labels, duplicate receipt protection, bin QR generation, Child QR putaway, retry handling, bin transfer, and stock quantity. Twelve frontend Vitest tests and one live Chromium GRN test passed on the existing ports 5173 and 8000. The Chromium test verified step-6 compatibility, Parent and Child lookup, and the saved-label print action. No physical print was part of that test. All disposable fixture records were rolled back or removed. The full TypeScript check still reports 44 existing errors.
- Downstream integration dependencies: ASN/gate/dock package scan and shipment line UX, component-level damage and split locations, pick/issue and intermediate QC by individual child, and explicit assembly consumption plus finished-goods/dispatch lineage to the original package. The assembly verification workflow still uses historical GRN batch QR links. The existing package registry and receipt association are the foundation for replacing that dependency in its module-specific implementation.

### Dispatch Operator role retirement (December 14, 2026)

- Removed Dispatch Operator from admin role catalogs and account creation/role assignment. Head Admin now receives only Warehouse Manager, Gate Security, GRN / Receiving, and Site Manager; Supplier Admin remains provisioned separately. The API rejects Dispatch role assignment and blocks reactivation of inactive legacy Dispatch accounts. Assembly Manager and Quality Inspector remain unavailable for assignment.
- Existing Dispatch Operator accounts were checked in the verified local `ams_business` database on `127.0.0.1:5432`: none were present, so no account data or sessions were changed.
- Kept dispatch workflow APIs, records, permission definitions, and historical role compatibility intact. Dispatch role claims currently map to `dispatch:read`, `dispatch:write`, and `dispatch:execute`; frontend role routing still exposes the dispatch workspace to legacy Dispatch/Dispatch Manager claims. Dispatch endpoints use authenticated-user dependencies rather than a Dispatch-only authorization check, so no operation was verified as exclusive to Dispatch Operator. Confirm the target role and authorization for dispatch create/pick/pack/load/exit and driver/vehicle/route actions during the dispatch module implementation; do not remove shared dispatch permissions before that review.
- Verification on existing ports 5173/8000: browser-rendered Head Admin Create User dropdown contains exactly the four allowed roles. Targeted backend authorization tests passed (65); frontend Vitest passed (15). Health endpoints returned 200. No users or business data were modified.

## 2026-12-14 · Fixed-template DG/AE material registration

- DG and AE physical registration now loads standard component applicability, quantity, UOM, and tracking from the persisted BOM templates. The registration request no longer accepts a client-submitted standard component list. Package-specific additions remain per-package and do not change templates.
- Added a migration from `20261214_single_material_qr` to `20261214_material_template_defaults`. It fills only missing template BOM values with explicitly provisional local defaults, preserving any existing non-null template configuration and all registered package/QR identities. Current local default: all 12 catalogue entries are provisionally associated with both DG and AE at 1 PCS, individual tracking. This is a testing assumption, not an MTU-confirmed specification. The UI labels it provisional.
- Simplified Add Material: select DG/AE, read-only name and next code, original Parent QR upload, expandable read-only template list, optional additional sub-materials, notes, and Save & Generate QRs. The API creates standard plus additional Child QR identities transactionally and links them to the uploaded Parent QR. Registration still writes no inventory.
- Local DB verification: loopback `ams_business`, Alembic head `20261214_material_template_defaults`; DG/AE each have 12 fully configured provisional components. Before the migration, a recoverable archive was created at `backend/business-service/backups/warehub-ams_business-before-template-defaults-20261214.dump`. Package, QR identity, material, and stock counts were all zero at verification; the migration does not update those tables.
- Verification: targeted package API tests passed (3); frontend Vitest passed (15); targeted ESLint and Python compile checks passed. Chromium rendered the existing supplier page and exercised type selection, auto-filled name/code, read-only component list, custom addition, image upload flow, and the simplified request payload with mocked API responses. A live authenticated supplier registration was not run because no disposable supplier test credentials were configured; no account was created or changed.
- Client confirmation still required for DG-vs-AE component allocation and each component's standard quantity, UOM, and tracking method. Replace the provisional defaults only after confirmation; existing registered packages retain their saved component and QR snapshots.


## 2026-12-15: Mandatory pre-assembly receipt inspection

- Confirm Receipt now opens an inspection for the existing material issue. A registered Parent QR resolves to the physical package's saved Child QRs. Individually issued children use the matching recorded pick. The inspection records issued, received, accepted, damaged, rejected and missing quantities. It checks the original scanned identity against the issued component. Failed results require remarks, and damaged or rejected components require a photo.
- Site Engineers submit inspections for their assigned units. Site Managers, Head Admins and authorized Warehouse users have read-only exception views. Photos are served through an authenticated request scoped to the inspection. Exception submission notifies Warehouse and keeps production blocked. A later passing inspection preserves earlier exceptions.
- Picking decrements rack and aggregate stock and records the material issue. Receipt QC records a separate inspection and creates the ordinary receipt only after acceptance. Neither the inspection nor its retry deducts stock. The production API requires a passed inspection and a ready receipt before starting. Legacy production already in progress or completed retains its history.
- Applied `preassembly_qc_20261215` to local `ams_business` at `127.0.0.1:5432` after validating the archive at `backend/business-service/backups/ams_business-pre-preassembly-qc-20261215.dump`. All 13 QR IDs, package links and payload hashes match the backup. There were zero persisted inspection rows after the rollback-only tests.
- Targeted backend verification completed with 30 passes and one skip. The rollback-only PostgreSQL test exercised the warehouse pick, pending and wrong-QR rejection, failed and missing quantities, protected evidence, scope checks, blocked production and consumption, reinspection, duplicate submission, production completion and final QC. It verified one material issue, one inventory movement, and one receipt.
- Chromium on port 5173 exercised the dialog against intercepted responses for pending QC, missing material, incorrect scan, correct Child QR and successful receipt. Port 8000 exposed both new inspection read routes in OpenAPI. Authenticated browser verification with the actual Site Engineer account and a fresh GRN-to-dispatch run remain outstanding.
- No dedicated workflow currently links an internal component return, repair, or replacement to a new valid warehouse issue for the same order. Exceptions remain held until a valid reinspection. Replacement with a different QR and legacy issues missing their original package scan require warehouse reconciliation.
