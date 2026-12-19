# Phase 0 Baseline Verification

**Date:** 2026-12-09  
**Branch:** `enterprise-readiness`  
**Status:** **Completed locally after Alembic head repair**

## 1. Scope and safety result

This document records the approved Phase 0 environment preparation. No AWS deployment, Azure infrastructure change, production database connection, migration execution, dependency installation, commit, push, or application source-code change was performed.

The isolated PostgreSQL server and database were created locally. Application schema initialization was intentionally not attempted because the repository has multiple Alembic heads.

## 2. Git preparation

Commands executed:

```powershell
git branch --show-current
git log -1 --oneline --decorate
git status --short
git switch -c enterprise-readiness
```

Actual result:

```text
main
802a3c1 (HEAD -> main, origin/prod, origin/main, origin/HEAD) Merge remote-tracking branch 'prod/Version-1' into main
 M backend/business-service/requirements.txt
 M frontend/package-lock.json
 M frontend/src/routeTree.gen.ts
?? Enterprise Software Checklist_1.pdf
?? docs/ENTERPRISE_SOFTWARE_CHECKLIST_STATUS.md
?? docs/PHASE_0_ARCHITECTURE_DISCOVERY_REPORT.md
?? docs/phase-0-readiness-map.html
Switched to a new branch 'enterprise-readiness'
```

Existing changes remain uncommitted and were not overwritten.

The deployment workflow in [`deploy.yml`](../../../.github/workflows/deploy.yml) triggers on pushes to `main`. The CI workflow includes `feature/**`, `fix/**`, and `chore/**`, but not `enterprise-readiness`. The new branch therefore does not match the automatic Azure deployment trigger.

Verify manually:

```powershell
git branch --show-current
git status --short
git diff --stat
```

## 3. Local PostgreSQL preparation

The machine has a local PostgreSQL 19 Windows service, `postgresql-x64-19`, accepting connections on `127.0.0.1:5432`. The existing `ams_business` role is non-superuser and does not have `CREATEDB`; it was not used to modify the existing application database.

An independent PostgreSQL cluster was initialized at:

```text
C:\Users\pavan\AppData\Local\Temp\wms-enterprise-pg
```

It runs on port `55432`, separate from the application service. The following synthetic local resources were created:

```text
Database: wms_enterprise_test
Role:     wms_enterprise_app
Host:     127.0.0.1
Port:     55432
```

The application role has `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, and `NOBYPASSRLS`. The local configuration is in [`.env.enterprise-test`](../../../.env.enterprise-test); it contains synthetic credentials only and is ignored by Git. Secret values are not reproduced here.

Actual connectivity evidence:

```text
127.0.0.1:55432 - accepting connections

current_user       | current_database   | inet_server_addr | inet_server_port
-------------------+--------------------+------------------+------------------
wms_enterprise_app | wms_enterprise_test | 127.0.0.1        | 55432

public_table_count
------------------
0
```

This confirms that the database is local, isolated, restricted, and empty. No production database was accessed.

### pgAdmin verification

Register a server in pgAdmin with:

```text
Host: 127.0.0.1
Port: 55432
Maintenance database: wms_enterprise_test
Username: wms_enterprise_app
Password: read locally from .env.enterprise-test
```

Run:

```sql
SELECT current_user, current_database(), inet_server_addr(), inet_server_port();
SELECT count(*) AS public_table_count
FROM pg_catalog.pg_tables
WHERE schemaname = 'public';
```

Expected result: port `55432` and table count `0`.

## 4. Alembic investigation and blocker

Read-only commands executed using the existing virtual environment:

```powershell
cd backend/business-service
..\.venv\Scripts\python.exe -m alembic heads
..\.venv\Scripts\python.exe -m alembic branches
```

Actual heads:

```text
20261115_align_storage_and_receiving_tables (head)
20261126_assembly_qc_checklist (head)
```

The migration graph has multiple branches and two heads. This blocks safe schema initialization because `alembic upgrade head` does not identify one unambiguous target revision.

No revisions were merged. The database was not stamped. No migrations were run.

## 5. Baseline verification status

The initial baseline was blocked by the two-head Alembic graph. After the approved merge revision was added, the isolated database was initialized successfully and the local baseline was executed.

| Test | Status | Reason |
|---|---|---|
| Backend startup against isolated DB | **Passed** | Uvicorn started on `127.0.0.1:18000`; Alembic-managed schema checks were skipped. |
| `/health` | **Passed** | HTTP 200, `UP`. |
| `/health/ready` | **Passed** | HTTP 200; database and scheduler reported healthy. |
| Valid synthetic staff login | **Passed** | HTTP 200; synthetic admin received an `ADMIN` role. |
| Invalid staff login | **Passed** | HTTP 401. |
| Protected API with valid token | **Passed** | Admin overview returned HTTP 200. |
| Protected API without token | **Passed** | Same endpoint returned HTTP 401. |
| Logout/session revocation | **Passed** | Logout returned HTTP 200; revoked-token reuse returned HTTP 401. |
| Role-based authorization | **Partially verified** | Admin authorization passed; cross-role denial needs a non-admin synthetic account. |
| Backend automated tests | **Passed** | 31 passed, 4 warnings, 3.69 seconds. |
| Frontend unit tests | **Passed** | 2 files and 9 tests passed, 1.38 seconds. |
| Frontend HTTP connectivity | **Passed** | Vite served HTTP 200 on `127.0.0.1:18080`. |
| Frontend Playwright E2E | **Not run** | Some test files contain hard-coded Azure URLs. |

The initial failed verification query referenced `dock_master`, which does not exist. The corrected table name is `dock_masters`; the synthetic bootstrap dock `RM-01` was then verified successfully. No Azure or production endpoint was used.

## 6. Safe future baseline procedure

After an approved migration-head resolution:

1. Confirm the branch is `enterprise-readiness`.
2. Confirm the target is `127.0.0.1:55432/wms_enterprise_test`.
3. Resolve the two Alembic heads in a separate approved change.
4. Run migrations only against the isolated database.
5. Start the backend with `.env.enterprise-test`.
6. Verify `/health` and `/health/ready`.
7. Start the frontend on port `8080`.
8. Set `APP_URL=http://localhost:8080` before Playwright.
9. Repeat login, session, logout, protected-route, and RBAC scenarios.
10. Capture terminal output and browser screenshots for each scenario.

Never run the default E2E command without overriding `APP_URL`; [`playwright.config.ts`](../../../frontend/playwright.config.ts) defaults to an Azure URL.

## 7. Troubleshooting and reusable guidance

Check the isolated server:

```powershell
& 'C:\Program Files\PostgreSQL\19\bin\pg_isready.exe' -h 127.0.0.1 -p 55432
```

Restart it if needed:

```powershell
& 'C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe' `
  -D 'C:\Users\pavan\AppData\Local\Temp\wms-enterprise-pg' `
  -o '"-p 55432 -h 127.0.0.1"' `
  -l 'C:\Users\pavan\AppData\Local\Temp\wms-enterprise-pg\server.log' start
```

If migrations show multiple heads, do not use `stamp`, manually merge revisions, bypass Alembic, or connect to the existing `ams_business` database. Review the graph and approve a separate migration decision.

Reusable principles for future FastAPI/PostgreSQL projects:

- Use separate connection strings for each environment.
- Use a disposable PostgreSQL cluster/database for migration tests.
- Use a restricted application role, never a database administrator role.
- Verify host, port, database, and current user before migrations.
- Treat multiple migration heads as a release blocker.
- Make E2E targets explicit and local during development.
- Disable or mock external email, storage, telemetry, AI, and message-broker integrations.
- Record actual output and label unexecuted tests as unverified.

## 8. Outstanding approval

The next required action is an approved migration-history investigation and repair plan. Authentication investigation and implementation should begin only after a usable isolated schema and local application baseline exist.
