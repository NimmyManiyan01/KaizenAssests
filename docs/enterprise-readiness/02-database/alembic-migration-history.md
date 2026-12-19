# Alembic Migration History and Multiple Heads

**Date:** 2026-12-09  
**Branch:** enterprise-readiness  
**Status:** Implemented and verified on the isolated local PostgreSQL database

## Concepts

A migration is a versioned, repeatable database change. Alembic applies those changes in order so development, test, staging, and production databases can be brought to a known schema version.

SQLAlchemy models describe the schema expected by Python code. Alembic migrations describe the operations needed to move a real database between schema versions. Models alone do not update an existing database.

`revision` identifies the current migration. `down_revision` identifies its parent. Alembic records applied revisions in `alembic_version`. A head is a revision with no child. `upgrade head` requires one unambiguous head; `upgrade heads` applies all heads but preserves a multi-head graph. A merge revision joins heads without repeating their schema operations.

## Original WMS issue

Before repair, `alembic heads` returned:

~~~text
20261115_align_storage_and_receiving_tables (head)
20261126_assembly_qc_checklist (head)
~~~

The common ancestor was `20261114_normalize_fg_codes`.

~~~text
20261114_serialize_fg_units
              |
20261114_normalize_fg_codes
        ┌─────┴──────────────────────────┐
        |                                 |
        v                                 v
20261115_align_storage_          20261125_material_sub_materials
and_receiving_tables                     |
                                         v
                              20261126_grn_package_checklist
                                         |
                                         v
                              20261126_numeric_zone_codes
                                         |
                                         v
                              20261126_assembly_qc_checklist
~~~

The branches were created by separate development work. The storage/receiving migration is in [20261115_align_storage_and_receiving_tables.py](../../../backend/business-service/alembic/versions/20261115_align_storage_and_receiving_tables.py). The later branch is represented by [20261125_material_sub_materials.py](../../../backend/business-service/alembic/versions/20261125_material_sub_materials.py), [20261126_grn_package_checklist.py](../../../backend/business-service/alembic/versions/20261126_grn_package_checklist.py), [20261126_numeric_zone_codes.py](../../../backend/business-service/alembic/versions/20261126_numeric_zone_codes.py), and [20261126_assembly_qc_checklist.py](../../../backend/business-service/alembic/versions/20261126_assembly_qc_checklist.py).

The first branch creates or aligns `cycle_count`, `cycle_count_item`, `stock_adjustment`, `material_return`, and `grn_receiving_session`. The second branch adds material and GRN JSON columns, normalizes zone codes, updates related labels, and adds the assembly QC checklist column. No direct conflicting table operation was found.

## Repair

The merge revision is [f8c2452d24bd_merge_storage_receiving_and_assembly_qc_.py](../../../backend/business-service/alembic/versions/f8c2452d24bd_merge_storage_receiving_and_assembly_qc_.py).

Its essential code is:

~~~python
revision: str = 'f8c2452d24bd'
down_revision: Union[str, None] = (
    '20261115_align_storage_and_receiving_tables',
    '20261126_assembly_qc_checklist',
)
branch_labels = None
depends_on = None

def upgrade() -> None:
    pass

def downgrade() -> None:
    pass
~~~

The revision gives the merge node its unique ID. The tuple preserves both original parents. The empty upgrade and downgrade functions prove that the merge changes migration history only; they do not create, drop, or alter tables.

It was generated with:

~~~powershell
cd C:\Users\pavan\KaizenAssests\backend\business-service
..\.venv\Scripts\python.exe -m alembic merge `
  -m "merge storage receiving and assembly QC migration heads" `
  20261115_align_storage_and_receiving_tables `
  20261126_assembly_qc_checklist
~~~

## Graph verification

Command:

~~~powershell
..\.venv\Scripts\python.exe -m alembic heads
~~~

Actual output:

~~~text
f8c2452d24bd (head)
~~~

Updated graph:

~~~text
20261115_align_storage_and_receiving_tables ─┐
                                             ├── f8c2452d24bd
20261126_assembly_qc_checklist ─────────────┘
~~~

## Isolated database initialization

Only this target was used:

~~~text
Host: 127.0.0.1
Port: 55432
Database: wms_enterprise_test
Role: wms_enterprise_app
~~~

Before migration, the actual database identity was `wms_enterprise_app`, `wms_enterprise_test`, port `55432`; `alembic_version` was absent and the public table count was `0`.

The effective Alembic settings were inspected with the password redacted:

~~~text
scheme: postgresql+asyncpg
user: wms_enterprise_app
host: 127.0.0.1
port: 55432
database: wms_enterprise_test
~~~

The command executed was:

~~~powershell
$cfg = Get-Content C:\Users\pavan\KaizenAssests\.env.enterprise-test | ConvertFrom-StringData
$env:DATABASE_URL = $cfg.DATABASE_URL
$env:ENVIRONMENT = 'test'
$env:STARTUP_SCHEMA_COMPATIBILITY = 'false'
cd C:\Users\pavan\KaizenAssests\backend\business-service
..\.venv\Scripts\python.exe -m alembic upgrade head
~~~

Actual result: exit code `0`. Alembic applied the full history, both branches, and then:

~~~text
Running upgrade 20261115_align_storage_and_receiving_tables,
20261126_assembly_qc_checklist -> f8c2452d24bd,
merge storage receiving and assembly QC migration heads
~~~

## Schema verification

`alembic current` returned:

~~~text
f8c2452d24bd (head) (mergepoint)
~~~

Database evidence:

~~~text
version_num: f8c2452d24bd
application_table_count: 118
~~~

Verified columns:

~~~text
assembly_quality_inspection.checklist: json, nullable
grn_line.rejected_sub_materials: json, nullable
material.sub_materials: json, nullable
~~~

Representative primary keys, foreign keys, unique constraints, and indexes were present for the new storage and receiving tables.

SQLAlchemy comparison found 81 imported model tables, no model tables missing from the database, and 119 database tables including `alembic_version`. The extra legacy/support tables require future ownership review but did not block initialization.

## Local application verification

The backend ran on `127.0.0.1:18000` using the isolated database. Kafka and Redis were redirected to unused loopback ports; Azure Key Vault, Azure Blob Storage, Gemini, SMTP, and external telemetry credentials were disabled.

| Check | Actual result |
|---|---|
| `GET /health` | HTTP 200, UP |
| `GET /health/ready` | HTTP 200, database and scheduler healthy |
| Valid synthetic admin login | HTTP 200 |
| Invalid password | HTTP 401 |
| Protected admin endpoint with token | HTTP 200 |
| Protected admin endpoint without token | HTTP 401 |
| Logout | HTTP 200 |
| Reuse revoked token | HTTP 401 |
| Frontend Vite on `127.0.0.1:18080` | HTTP 200 |

The synthetic administrator was `enterprise_admin`; credentials are not documented.

## Automated tests

Backend command:

~~~powershell
..\.venv\Scripts\python.exe -m pytest -v --maxfail=5
~~~

Actual result: `31 passed, 4 warnings in 3.69s`.

Frontend command:

~~~powershell
npm run test
~~~

Actual result: `2` test files and `9` tests passed in `1.38s`.

Playwright E2E was not run because the configuration defaults to Azure and some test files contain hard-coded Azure URLs. Local E2E requires a separate URL-isolation change.

## pgAdmin verification

Register host `127.0.0.1`, port `55432`, maintenance database `wms_enterprise_test`, and role `wms_enterprise_app`. Keep the password hidden.

Run:

~~~sql
SELECT current_user, current_database(), inet_server_addr(), inet_server_port();
SELECT version_num FROM alembic_version;
SELECT count(*) AS application_table_count
FROM pg_catalog.pg_tables
WHERE schemaname = 'public' AND tablename <> 'alembic_version';

SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND ((table_name = 'assembly_quality_inspection' AND column_name = 'checklist')
    OR (table_name = 'material' AND column_name = 'sub_materials')
    OR (table_name = 'grn_line' AND column_name = 'rejected_sub_materials'));
~~~

Capture screenshots of the pgAdmin connection, `alembic_version`, table count, new columns, terminal graph, and health responses.

## Troubleshooting and rollback

Start the isolated cluster:

~~~powershell
& 'C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe' `
  -D 'C:\Users\pavan\AppData\Local\Temp\wms-enterprise-pg' `
  -o '"-p 55432 -h 127.0.0.1"' `
  -l 'C:\Users\pavan\AppData\Local\Temp\wms-enterprise-pg\server.log' start
~~~

Stop it:

~~~powershell
& 'C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe' `
  -D 'C:\Users\pavan\AppData\Local\Temp\wms-enterprise-pg' stop -m fast
~~~

Do not use `alembic stamp` to conceal schema drift or rewrite prior migrations. Recovery should use a disposable database recreation or backup restore.

## Preventing future multiple heads

1. Make each new migration descend from the approved current head.
2. Run `alembic heads` in CI and fail on unexpected multiple heads.
3. Review generated migrations before applying them.
4. Test fresh upgrades and upgrades from the last supported revision.
5. Review destructive data migrations separately.
6. Use isolated databases for migration tests.
7. Use an explicit merge revision when parallel branches are genuinely independent.

## Final status

The multiple-head issue is resolved and verified locally. The isolated schema initialized successfully, the database revision matches `f8c2452d24bd`, the application started against the isolated database, health/authentication smoke tests passed, and backend/frontend unit tests passed.

Remaining limitations: cross-role authorization needs a separately seeded non-admin account; Playwright E2E remains unverified because of Azure URL coupling; and legacy tables outside imported SQLAlchemy metadata require future review.
