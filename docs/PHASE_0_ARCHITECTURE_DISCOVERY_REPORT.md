# Phase 0 — Architecture Discovery Report

## Scope

This document records a read-only investigation of the KaizenAssests Warehouse Management System (WMS/AMS). No application code, dependencies, database migrations, production infrastructure, or deployment configuration was changed during this phase.

The primary production-readiness source is [WMS Application Production-Readiness & Go-Live Checklist](./audit/WMS_APPLICATION_PRODUCTION_CHECKLIST.md).

The repository had pre-existing uncommitted changes when this investigation began:

- `backend/business-service/requirements.txt` — Uvicorn changed from `0.34.0` to `0.33.0`.
- `frontend/package-lock.json` — modified.
- `frontend/src/routeTree.gen.ts` — modified.

These changes were not made as part of Phase 0.

## 1. Architecture discovery concept

Architecture discovery builds an evidence-based map of how a system is structured and how requests, data, security controls, deployments, and operational workflows move through it.

The purpose is to distinguish:

- What exists in source code.
- What is configured but not proven to be deployed.
- What is documented but not implemented.
- What requires external Azure or organizational verification.
- What is missing or risky.

For an enterprise WMS, a screen or API is not production-ready by itself. It also needs secure identity and authorization, transactional database behavior, auditability, recovery and availability, operational monitoring, deployment safety, and evidence that production matches the source configuration.

## 2. Actual technology stack

### Frontend

Evidence: [frontend/package.json](../frontend/package.json:1)

- React 19.2 and TypeScript 5.8.
- Vite 8.1.
- TanStack Router and TanStack Start.
- TanStack React Query.
- Tailwind CSS 4 and Radix UI.
- Vitest, Testing Library, and Playwright.
- Three.js and React Three Fiber.
- Zod and React Hook Form.
- QR/barcode and OCR-related browser libraries.

The development server runs on port 8080 through [frontend/package.json](../frontend/package.json:6).

The frontend uses TanStack Start/Nitro SSR through [frontend/src/server.ts](../frontend/src/server.ts:89), rather than being a static-only SPA.

### Backend

Evidence: [backend/business-service/pyproject.toml](../backend/business-service/pyproject.toml:1)

- Python `>=3.12,<3.14`.
- FastAPI 0.115.6 and Uvicorn.
- Pydantic v2 and pydantic-settings.
- SQLAlchemy 2 async and asyncpg.
- Alembic migrations.
- aiokafka and Redis client dependencies.
- JWT/JWKS support through python-jose.
- APScheduler.
- OpenTelemetry.
- Google Gemini integration.
- Pillow, ReportLab, OpenCV, and OCR dependencies.

The backend entry point is [backend/business-service/app/main.py](../backend/business-service/app/main.py:362).

### Database

The primary database is PostgreSQL.

- Async connection URL: [backend/business-service/app/config/settings.py](../backend/business-service/app/config/settings.py:28).
- PostgreSQL async engine and pool: [backend/business-service/app/database/session.py](../backend/business-service/app/database/session.py:22).
- Alembic migration environment: [backend/business-service/alembic/env.py](../backend/business-service/alembic/env.py:112).
- PostgreSQL UUID and SQLAlchemy naming conventions: [backend/business-service/app/database/base.py](../backend/business-service/app/database/base.py:12).

The repository contains 185 migration files. The migration graph currently has multiple heads; this was also confirmed by the local command output:

```text
Multiple head revisions are present for given argument 'head'
```

This is a migration governance risk because releases cannot safely target one unambiguous schema revision.

## 3. Frontend architecture

### Route architecture

The frontend uses file-based TanStack routes for:

- Authentication.
- Supplier portal.
- Gate operations.
- Dock management.
- Receiving and GRN.
- Warehouse and inventory.
- Putaway.
- Assembly and quality.
- Dispatch.
- Administration.
- Notifications and reports.

Representative routes include:

- [frontend/src/routes/login.tsx](../frontend/src/routes/login.tsx:28)
- [frontend/src/routes/gate-dashboard.tsx](../frontend/src/routes/gate-dashboard.tsx:1)
- [frontend/src/routes/receiving.tsx](../frontend/src/routes/receiving.tsx:1)
- [frontend/src/routes/inventory.tsx](../frontend/src/routes/inventory.tsx:1)
- [frontend/src/routes/assembly.production.tsx](../frontend/src/routes/assembly.production.tsx:1)
- [frontend/src/routes/dispatch-orders.tsx](../frontend/src/routes/dispatch-orders.tsx:1)
- [frontend/src/routes/admin_.users.tsx](../frontend/src/routes/admin_.users.tsx:1)

The generated route tree is [frontend/src/routeTree.gen.ts](../frontend/src/routeTree.gen.ts:1).

### Root route guard

The root route allows `/` and `/login`, then calls `requireRouteAccess()` for protected paths:

[frontend/src/routes/__root.tsx](../frontend/src/routes/__root.tsx:101)

The access implementation is in [frontend/src/lib/auth-utils.ts](../frontend/src/lib/auth-utils.ts:177).

### Frontend session storage

Authentication state is stored in `sessionStorage`, giving tab-scoped sessions:

[frontend/src/lib/auth-utils.ts](../frontend/src/lib/auth-utils.ts:25)

The session is cleared from both `localStorage` and `sessionStorage` during cleanup:

[frontend/src/lib/auth-utils.ts](../frontend/src/lib/auth-utils.ts:46)

No complete inactivity timeout implementation was found.

### Frontend security headers

The SSR server adds:

- `X-Frame-Options`.
- `X-Content-Type-Options`.
- `Referrer-Policy`.
- `Strict-Transport-Security`.
- `Content-Security-Policy`.

Evidence: [frontend/src/server.ts](../frontend/src/server.ts:21).

The repository cannot prove that the deployed Azure frontend returns these headers. A live HTTPS probe is required.

### Frontend API client

The central API client is [frontend/src/lib/api-client.ts](../frontend/src/lib/api-client.ts:8). It resolves the backend URL, reads the session token, adds bearer authentication, adds warehouse context, caches/deduplicates selected GET requests, retries some transient GET failures, and normalizes API errors.

The request lifecycle begins at [frontend/src/lib/api-client.ts](../frontend/src/lib/api-client.ts:131).

The client still sends identity/context headers such as `X-User-Roles`, `X-User-Name`, `X-Employee-Id`, and warehouse headers:

[frontend/src/lib/api-client.ts](../frontend/src/lib/api-client.ts:174)

The production client should ideally rely only on the bearer token for authoritative identity and authorization.

## 4. Backend architecture

The backend follows a modular layered structure:

```text
app/
  common/
  config/
  database/
  events/
  kafka/
  logging/
  middleware/
  security/
  services/
  workers/
  modules/
    admin/
    assembly/
    dispatch/
    dock/
    gate/
    notification/
    quarantine/
    receiving/
    reporting/
    returns/
    storage/
    warehouse/
```

Implemented modules generally contain `domain`, `application`, `infrastructure/api`, and `infrastructure/persistence` layers.

The main router registration is in [backend/business-service/app/main.py](../backend/business-service/app/main.py:415). It registers warehouse, dock, receiving, returns, storage, notifications, gate, assembly, dispatch, search, auth, admin, reporting, assistant, inventory, and requisition routers.

## 5. Authentication flow

The application supports database-backed staff/supplier sessions and external RS256/JWKS validation.

### Staff login call chain

```text
Login page
  → frontend API client
  → POST /api/v1/auth/login
  → FastAPI auth router
  → UserAccount lookup
  → password verification
  → UserSession insert
  → hashed token returned
  → sessionStorage
```

The login page starts the request at [frontend/src/routes/login.tsx](../frontend/src/routes/login.tsx:85).

The API client sends the request at [frontend/src/lib/api-client.ts](../frontend/src/lib/api-client.ts:348).

The backend mounts the authentication router at [backend/business-service/app/main.py](../backend/business-service/app/main.py:432), and the login endpoint is defined at [backend/business-service/app/security/router.py](../backend/business-service/app/security/router.py:191).

The endpoint looks up the account, checks status and lockout, verifies the password, creates a random session token, stores its SHA-256 hash, creates a `UserSessionModel`, and commits the transaction:

[backend/business-service/app/security/router.py](../backend/business-service/app/security/router.py:225)

The returned token is stored by the frontend at [frontend/src/lib/api-client.ts](../frontend/src/lib/api-client.ts:361).

### Password hashing

Passwords use salted PBKDF2-HMAC-SHA256 with 600,000 iterations:

[backend/business-service/app/security/passwords.py](../backend/business-service/app/security/passwords.py:11)

Legacy SHA-256 hashes are accepted only for migration and rehashed after successful login:

[backend/business-service/app/security/passwords.py](../backend/business-service/app/security/passwords.py:55)

### Session validation

Database session tokens are checked against `user_session` for token hash, active status, expiry, revocation, and active account status:

[backend/business-service/app/security/dependencies.py](../backend/business-service/app/security/dependencies.py:179)

External JWT validation is supported through [backend/business-service/app/security/jwt.py](../backend/business-service/app/security/jwt.py:1).

### Authentication middleware

Non-public HTTP routes are intercepted by [backend/business-service/app/middleware/auth_enforcement.py](../backend/business-service/app/middleware/auth_enforcement.py:86).

Public routes include health, documentation, authentication, static media, short links, and one anonymous assistant endpoint.

## 6. Authorization and RBAC

Authorization operates at both frontend and backend levels.

Frontend role checks use TanStack `beforeLoad`, for example [frontend/src/routes/admin.tsx](../frontend/src/routes/admin.tsx:46) and [frontend/src/routes/gate-dashboard.tsx](../frontend/src/routes/gate-dashboard.tsx:26).

Backend authorization uses `require_permission()` in [backend/business-service/app/security/dependencies.py](../backend/business-service/app/security/dependencies.py:558).

Representative receiving endpoint:

[backend/business-service/app/modules/receiving/infrastructure/api/router.py](../backend/business-service/app/modules/receiving/infrastructure/api/router.py:114)

```python
_user = Depends(require_permission("receiving:read"))
```

Missing permissions return HTTP 403 from [backend/business-service/app/security/dependencies.py](../backend/business-service/app/security/dependencies.py:578).

## 7. API request lifecycle

```text
Browser route/component
  ↓
frontend/src/lib/api-client.ts
  ↓
Authorization: Bearer token
  ↓
FastAPI middleware stack
  ↓
AuthenticationEnforcementMiddleware
  ↓
RequestContextMiddleware
  ↓
get_current_user()
  ↓
Session/JWT validation
  ↓
require_permission()
  ↓
API router
  ↓
UnitOfWork/repository
  ↓
SQLAlchemy AsyncSession
  ↓
PostgreSQL
```

Middleware registration is in [backend/business-service/app/main.py](../backend/business-service/app/main.py:397).

CORS is configured at [backend/business-service/app/main.py](../backend/business-service/app/main.py:404), including broad Azure Container Apps and custom-domain regexes.

## 8. Database and transaction management

### Connection pool

The PostgreSQL engine uses `pool_size`, `max_overflow`, `pool_recycle=1800`, and `pool_pre_ping=True`:

[backend/business-service/app/database/session.py](../backend/business-service/app/database/session.py:30)

### Unit of Work

The `UnitOfWork` commits on successful exit and rolls back on exceptions:

[backend/business-service/app/database/session.py](../backend/business-service/app/database/session.py:47)

The FastAPI dependency is defined at [backend/business-service/app/database/session.py](../backend/business-service/app/database/session.py:81).

### Concurrency control

Inventory, putaway, receiving, assembly, and dispatch code uses PostgreSQL row locks with `with_for_update()`.

Examples:

- [inventory_router.py](../backend/business-service/app/modules/storage/infrastructure/api/inventory_router.py:293)
- [putaway_quantity.py](../backend/business-service/app/modules/storage/application/putaway_quantity.py:21)
- [finished_goods.py](../backend/business-service/app/modules/assembly/infrastructure/finished_goods.py:108)

### Schema migrations

Alembic imports all module models before migration execution:

[backend/business-service/alembic/env.py](../backend/business-service/alembic/env.py:19)

The application also contains development-only schema compatibility DDL:

[backend/business-service/app/main.py](../backend/business-service/app/main.py:61)

Production is intended to set `STARTUP_SCHEMA_COMPATIBILITY=false`:

[backend/business-service/app/main.py](../backend/business-service/app/main.py:307)

The current multiple-head migration graph must be resolved before release-safe migration automation can be established.

## 9. End-to-end WMS workflows

```text
Authentication
  ↓
Supplier PO/ASN
  ↓
Gate arrival and vehicle verification
  ↓
Dock allocation
  ↓
Receiving and GRN
  ↓
Damage/quarantine handling
  ↓
Putaway and inventory
  ↓
Assembly material requests
  ↓
Production and quality inspection
  ↓
Finished-goods traceability
  ↓
Dispatch and loading
  ↓
Outbound gate exit
  ↓
Reporting, notifications and audit
```

The frontend route inventory and backend router registration support this flow. Key rule implementations include:

- Receiving/GRN: [receiving router](../backend/business-service/app/modules/receiving/infrastructure/api/router.py:114)
- Putaway/inventory locking: [inventory router](../backend/business-service/app/modules/storage/infrastructure/api/inventory_router.py:370)
- Finished-goods allocation locking: [finished goods service](../backend/business-service/app/modules/assembly/infrastructure/finished_goods.py:169)
- Default warehouse/admin bootstrap: [bootstrap.py](../backend/business-service/app/bootstrap.py:24)

## 10. Logging, exceptions and audit

### Logging

Structured JSON logging is configured in [backend/business-service/app/logging/logger.py](../backend/business-service/app/logging/logger.py:57). Correlation IDs are added to log records by [logger.py](../backend/business-service/app/logging/logger.py:14).

### Correlation IDs

[RequestContextMiddleware](../backend/business-service/app/middleware/request_context.py:35) accepts an incoming request ID or generates a UUID, then returns `X-Request-Id` and `X-Correlation-Id` response headers.

### Exception handling

Domain, validation, database, and unexpected exceptions are registered in [error_handler.py](../backend/business-service/app/middleware/error_handler.py:53).

Potential risk: unexpected errors include the first line of the exception in the HTTP response at [error_handler.py](../backend/business-service/app/middleware/error_handler.py:98), which could reveal implementation or database details.

### Audit logging

State-changing API requests are asynchronously persisted to `system_audit_log` by [audit_log.py](../backend/business-service/app/middleware/audit_log.py:55).

GET, OPTIONS, and HEAD requests are skipped at [audit_log.py](../backend/business-service/app/middleware/audit_log.py:61).

Writes are scheduled with `asyncio.create_task()` at [audit_log.py](../backend/business-service/app/middleware/audit_log.py:102). This reduces response latency but creates a durability risk if the process crashes before the background task commits.

## 11. External services and integrations

### Kafka

Kafka is used by the outbox relay:

- Producer: [producer.py](../backend/business-service/app/kafka/producer.py:31)
- Relay: [outbox_relay.py](../backend/business-service/app/workers/outbox_relay.py:19)
- Consumer: [notification_consumer.py](../backend/business-service/app/workers/notification_consumer.py:1)

Kafka startup failures are swallowed during startup at [main.py](../backend/business-service/app/main.py:314). The backend can therefore start without Kafka, but event delivery and notification processing are unavailable.

### Redis

Redis is configured at [settings.py](../backend/business-service/app/config/settings.py:59), but no active Redis client usage was found in the application source. It is configured/planned but not demonstrated as an active runtime dependency.

### Azure Blob Storage

The application supports local storage and Azure Blob Storage through [storage.py](../backend/business-service/app/services/storage.py:136). If Azure storage is unavailable, it falls back to local storage at [storage.py](../backend/business-service/app/services/storage.py:212).

This is suitable for local development but creates a multi-replica consistency risk in production.

### Gemini, SMTP and OCR

Gemini configuration exists in [settings.py](../backend/business-service/app/config/settings.py:66), SMTP integration exists in [email_utils.py](../backend/business-service/app/common/email_utils.py:1), and OCR dependencies are declared in [pyproject.toml](../backend/business-service/pyproject.toml:23). These integrations require external credentials and live validation.

## 12. Tests and coverage evidence

### Backend

The repository contains five backend test modules:

- [test_health_and_security.py](../backend/business-service/tests/test_health_and_security.py)
- [test_asn_status_resolution.py](../backend/business-service/tests/test_asn_status_resolution.py)
- [test_default_dock_policy.py](../backend/business-service/tests/test_default_dock_policy.py)
- [test_gate_dashboard_metrics.py](../backend/business-service/tests/test_gate_dashboard_metrics.py)
- [test_replacement_claims_workflow.py](../backend/business-service/tests/test_replacement_claims_workflow.py)

CI runs backend tests at [.github/workflows/ci.yml](../.github/workflows/ci.yml:62):

```text
pytest -v --maxfail=5
```

No coverage command or coverage threshold is configured.

### Frontend

Unit tests include:

- [frontend/tests/auth.test.tsx](../frontend/tests/auth.test.tsx)
- [frontend/tests/journey-kinematics.test.tsx](../frontend/tests/journey-kinematics.test.tsx)

Playwright E2E coverage includes landing, authentication, administration, gate, dock, receiving, warehouse, assembly, dispatch, supplier portal, reports, notifications, and performance scenarios.

The default E2E target is a deployed Azure URL from [frontend/playwright.config.ts](../frontend/playwright.config.ts:3), overridable through `APP_URL`.

Test presence and CI commands are verified. Current pass status, percentage coverage, and production regression confidence are unverified because no tests were executed in Phase 0.

## 13. Deployment and CI/CD

### Continuous integration

The CI workflow performs Python compilation, Ruff linting, backend tests, frontend `npm ci`, frontend lint, frontend Vitest, and Docker build validation:

[.github/workflows/ci.yml](../.github/workflows/ci.yml:29)

### Continuous deployment

The deployment workflow logs into Azure, records existing images, builds and publishes backend/frontend images, updates Container Apps, probes health endpoints, and rolls back images when probes fail:

[.github/workflows/deploy.yml](../.github/workflows/deploy.yml:40)

Important gap: the deploy workflow does not execute Alembic migrations before updating application containers. Image updates begin at [deploy.yml](../.github/workflows/deploy.yml:118).

### Containers

The backend container uses Python 3.12, runs as non-root `appuser`, exposes port 8000, and runs four Uvicorn workers:

[backend/business-service/Dockerfile](../backend/business-service/Dockerfile:57)

The frontend container uses Node 20, runs as the non-root `node` user, exposes port 8080, and serves TanStack Start/Nitro output:

[frontend/Dockerfile](../frontend/Dockerfile:34)

## 14. Azure configuration

### Present in the repository

The Bicep templates define:

- Virtual network and subnets.
- Container Apps environment.
- PostgreSQL Flexible Server.
- Key Vault.
- Storage Account and Blob container.
- Managed identity.
- Container health probes.
- Container scaling rules.
- PostgreSQL TLS configuration.
- PostgreSQL backups.
- Application Insights alert templates.

Relevant files:

- [infrastructure/azure/main.bicep](../infrastructure/azure/main.bicep:30)
- [infrastructure/azure/modules/vnet.bicep](../infrastructure/azure/modules/vnet.bicep:10)
- [infrastructure/azure/modules/container-apps.bicep](../infrastructure/azure/modules/container-apps.bicep:52)
- [infrastructure/azure/modules/postgresql.bicep](../infrastructure/azure/modules/postgresql.bicep:26)
- [infrastructure/azure/modules/keyvault.bicep](../infrastructure/azure/modules/keyvault.bicep:10)
- [infrastructure/azure/modules/storage.bicep](../infrastructure/azure/modules/storage.bicep:7)

### Not verifiable from the repository

The source cannot prove:

- Which Bicep resources were deployed.
- Current resource-group state.
- Firewall rules.
- Key Vault role assignments.
- Container App revisions.
- Current database backup settings.
- Managed identity permissions.
- Custom-domain bindings.
- Application Insights connection strings.
- Log Analytics configuration.
- Alert action groups.
- Production secrets.
- Current external authentication service.

The inspected Bicep creates a user-assigned managed identity in [container-apps.bicep](../infrastructure/azure/modules/container-apps.bicep:46), but no explicit Key Vault role assignment was found in the inspected IaC files.

## 15. Highest-risk findings

1. Authentication endpoint rate limiting is absent.
2. The frontend sends custom identity headers that should not be authoritative in production.
3. No complete inactivity timeout exists.
4. CORS allows broad Azure-domain patterns.
5. Local filesystem fallback can break uploaded-file availability across replicas.
6. Alembic has multiple heads.
7. Deployment does not run database migrations as a release gate.
8. CI has no image vulnerability scanning.
9. Key Vault managed identity role assignment is not visible in the IaC.
10. Geo-redundant database backup is disabled in the Bicep.
11. No disaster-recovery restoration drill is represented.
12. Unexpected backend errors may expose exception text.
13. Asynchronous audit writes can be lost during abrupt process termination.
14. Redis is configured but not demonstrably used for rate limiting or coordination.
15. Several Azure claims in documentation require live-cloud verification.

## 16. Preliminary checklist mapping

The following statuses are preliminary and based on source inspection. “Implemented and verified” means direct repository evidence exists; it does not mean that the live Azure deployment has been verified.

| Requirement | Layer | Preliminary status | Summary |
|---|---|---|---|
| FE-SEC-01 | Frontend | Implemented and verified | `sessionStorage` is used in [auth-utils.ts](../frontend/src/lib/auth-utils.ts:35). |
| FE-SEC-02 | Frontend | Missing | No idle timer was found. |
| FE-SEC-03 | Frontend | Implemented and verified | Root `beforeLoad` calls `requireRouteAccess()`. |
| FE-SEC-04 | Frontend/Azure | Partially implemented | Headers exist in [server.ts](../frontend/src/server.ts:21); live deployment is unverified. |
| FE-SEC-05 | Frontend/API | Partially implemented | Custom identity headers remain in [api-client.ts](../frontend/src/lib/api-client.ts:174). |
| FE-UX-01 | Frontend | Partially implemented | Submission guards exist in selected screens; all mutations need systematic verification. |
| FE-UX-02 | Frontend/API | Implemented and verified | Zod/React Hook Form and backend Pydantic validation exist. |
| FE-UX-03 | Frontend | Partially implemented | Requires viewport-based browser verification. |
| FE-UX-04 | Frontend/API | Partially implemented | Error boundaries and API normalization exist; production leakage needs testing. |
| BE-SEC-01 | Backend/Azure | Partially implemented | Database sessions exist; production identity and deployment are unverified. |
| BE-SEC-02 | Backend/Azure | Missing | No active login rate limiter was found. |
| BE-SEC-03 | Backend | Implemented and verified | `get_current_user()` and `require_permission()` exist. |
| BE-SEC-04 | Backend | Partially implemented | CORS exists but includes broad regexes. |
| BE-SEC-05 | Backend/Deployment | Partially implemented | Docs can be disabled, but deployed values are unverified. |
| BE-REL-01 | Backend/Database | Implemented and verified | Unit of Work commits and rolls back. |
| BE-REL-02 | Backend | Partially implemented | Central handlers exist; response schema consistency needs testing. |
| BE-REL-03 | Backend/Database | Partially implemented | Runtime DDL is gated, but startup still performs limited database maintenance. |
| BE-REL-04 | Backend/Azure | External configuration required | Blob storage exists, but local fallback remains enabled. |
| WMS-DOM-01 | Backend/Database | Implemented and verified | GRN rules and validation are represented in code. |
| WMS-DOM-02 | Backend/Database | Implemented and verified | Capacity checks and row locks exist. |
| WMS-DOM-03 | Backend/Azure | External configuration required | Claims and storage paths exist; Blob and notification delivery need live proof. |
| WMS-DOM-04 | Backend/Database | Implemented and verified | Sequence/uniqueness logic exists; duplicate-write testing is incomplete. |
| DB-SCH-01 | Database | Partially implemented | Explicit keys exist; full database count was not independently verified. |
| DB-SCH-02 | Database | Partially implemented | Many foreign keys exist; full schema inspection remains pending. |
| DB-SCH-03 | Database | Unverified | Indexes exist, but query plans and index counts were not inspected. |
| DB-SCH-04 | Database/Operations | Partially implemented | GET filtering exists; partitioning/retention was not found. |
| DB-SEC-01 | Azure | External configuration required | Firewall state cannot be verified from source. |
| DB-SEC-02 | Backend/Azure | External configuration required | TLS is specified but live connection behavior is unverified. |
| DB-SEC-03 | Backend/Database | Implemented and verified | PBKDF2-HMAC-SHA256 uses 600,000 iterations. |
| DB-SEC-04 | Database/Azure | Partially implemented | Dedicated application-user grants were not defined in IaC. |
| AZ-INF-01 | Azure | External configuration required | Key Vault and secret references exist; deployment and secret access are unverified. |
| AZ-INF-02 | Azure | External configuration required | Managed identity exists; role assignments were not found. |
| AZ-INF-03 | Azure | Implemented in IaC, deployment unverified | Liveness/readiness probes exist in [container-apps.bicep](../infrastructure/azure/modules/container-apps.bicep:115). |
| AZ-INF-04 | Azure | External configuration required | Custom-domain state cannot be proven from source. |
| DR-BC-01 | Azure | Implemented in IaC, deployment unverified | PostgreSQL backup retention is configured for 35 days. |
| DR-BC-02 | Azure | Implemented in IaC, deployment unverified | Storage auto-grow is enabled in Bicep. |
| DR-BC-03 | Azure | Partially implemented | Geo-redundant backup is explicitly disabled. |
| DR-BC-04 | Operations/Azure | Missing | No restoration runbook or drill was found. |
| PERF-01 | Azure | Implemented in IaC, deployment unverified | Production SKU is configured as `Standard_D2ds_v5`. |
| PERF-02 | Backend/Database | Implemented and verified | Pool size, overflow, recycling, and pre-ping are configured. |
| PERF-03 | Backend | Partially implemented | Async audit writes exist but have crash-loss risk. |
| PERF-04 | Azure | Implemented in IaC, deployment unverified | Container scaling rules exist. |
| MON-01 | Azure | External configuration required | Structured stdout exists; actual Log Analytics wiring is unverified. |
| MON-02 | Backend/Azure | External configuration required | OpenTelemetry/App Insights hooks exist; credentials and exporter deployment are unverified. |
| MON-03 | Azure | External configuration required | Alert templates exist; deployment and action groups are unverified. |
| MON-04 | Backend/Operations | Implemented and verified | Correlation IDs and response headers are implemented. |
| CICD-01 | CI/CD | Implemented and verified | CI runs compilation, linting, tests, and Docker builds. |
| CICD-02 | CI/CD/Azure | Implemented in workflow, deployment unverified | Rollback logic exists in [deploy.yml](../.github/workflows/deploy.yml:175). |
| CICD-03 | CI/CD/Database | Missing | Deployment does not run Alembic before image rollout. |
| CICD-04 | CI/CD/Security | Missing | No Trivy, Defender, or equivalent image scan was found. |

## Recommended first learning topic

The recommended first topic is end-to-end authentication, session management, and RBAC because it crosses every application layer:

```text
Frontend login
  → API client
  → FastAPI authentication endpoint
  → password verification
  → database session persistence
  → bearer token handling
  → middleware
  → dependency-based identity resolution
  → permission enforcement
  → frontend route guards
```

It directly affects FE-SEC-01 through FE-SEC-05, BE-SEC-01 through BE-SEC-04, password security, audit attribution, and future Azure identity integration.

## Phase 0 conclusion

Phase 0 architecture discovery is complete. No application code or infrastructure was modified. The next phase should begin only after review and approval of the authentication/RBAC learning topic and the specific first requirement to analyze.
