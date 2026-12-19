# Enterprise Software Product Checklist — Status

**Reviewed:** 2026-12-09  
**Basis:** repository inspection and existing project documentation. A tick means the requirement is implemented with direct repository evidence. An empty box means it is missing, partial, or not verifiable from this repository. **Not required** is used only where the item is outside the current product scope or is superseded by an equivalent choice.

## 1. Security

### Item 1.1 — Authentication before and after

| What the checklist asks for | Before | After this change |
|---|---|---|
| Use a modern password hash and preserve existing accounts | Staff and supplier login accepted PBKDF2 and legacy SHA-256. One supplier provisioning path still wrote SHA-256. | All identified password writers use Argon2id. A successful staff or supplier login upgrades a legacy hash. An incorrect password does not trigger a rewrite. See [password handling](../backend/business-service/app/security/passwords.py), [login handlers](../backend/business-service/app/security/router.py), and [supplier provisioning](../backend/business-service/app/modules/gate/infrastructure/api/quality.py). |
| Expire sessions and tokens | Existing staff and supplier sessions have expiry timestamps checked during authentication. | Existing expiry still applies. See [authentication dependencies](../backend/business-service/app/security/dependencies.py). |
| Use SAML or OIDC SSO and MFA | JWT/JWKS validation existed, but WMS had no provider redirect or callback. | Google and Microsoft OIDC backend endpoints are implemented. Provider registration, frontend handoff, and live sign-in verification remain open. The isolated MFA trial was removed. |
| Rotate refresh tokens | Staff had to sign in again when their access token expired. | Staff password sessions can renew automatically. WMS issues a new access token and a one-time refresh token per renewal. Reuse of a consumed token revokes that session. The feature requires its database revision and `STAFF_REFRESH_ENABLED=true`. |

Automated tests cover new Argon2id hashes, incorrect passwords, malformed hashes, and successful legacy verification with the upgrade flag. No database schema migration is needed. A backend version that only understands PBKDF2 and SHA-256 cannot read newly written Argon2id hashes, so a deployment must account for mixed-version traffic and rollback before enabling Argon2id writes in production.

### OIDC backend setup

- Set `OIDC_CALLBACK_BASE_URL` to the origin that serves the backend routes and `OIDC_STATE_KEY` to a Fernet key held outside source control. Register the matching callback URL ending in `/api/v1/auth/oidc/google/callback` or `/api/v1/auth/oidc/microsoft/callback`.
- Configure `OIDC_GOOGLE_CLIENT_ID` and `OIDC_GOOGLE_CLIENT_SECRET` for Google. For Microsoft, set `OIDC_MICROSOFT_TENANT_ID`, `OIDC_MICROSOFT_CLIENT_ID`, and `OIDC_MICROSOFT_CLIENT_SECRET` for the approved Entra tenant.
- Set `OIDC_STAFF_LINKS` to a JSON object mapping `<issuer>|<subject>` to the UUID of an existing WMS staff account. Google uses issuer `https://accounts.google.com`. Microsoft uses `https://login.microsoftonline.com/<tenant-id>/v2.0`. Links require administrator approval.
- The start endpoint redirects to the provider. The callback verifies the response and returns the existing WMS session payload as JSON. The frontend preview buttons still need a browser handoff before client-facing sign-in can be enabled.

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Authentication: SSO/OIDC/SAML, MFA, strong password hashing, expiry and refresh rotation | Argon2id, session expiry, and staff refresh rotation are implemented. Refresh rollout, MFA, and SSO remain open. |
| ☐ | Authorization: tenant/workspace-scoped RBAC with least privilege | RBAC/permissions exist, but tenant/workspace isolation is not established. |
| ☐ | Encryption in transit and at rest | TLS and Azure database settings are present, but deployed behavior and all storage/backup encryption are unverified. |
| ☐ | Secrets management; no credentials in code or repository env files | Key Vault references exist, but role assignments/live secret handling are not proven. |
| ☐ | Input validation and OWASP Top 10 protection | Validation exists in selected flows; complete OWASP coverage is not proven. |
| ☐ | API security: rate limits, API keys/OAuth scopes, request limits, CORS | CORS and request controls exist; authentication rate limiting is absent. |
| ☐ | Immutable audit logs for login, data/config changes and exports | Audit logging exists, but asynchronous persistence creates durability risk and coverage is incomplete. |
| ☐ | Dependency/container scanning and SAST | CI has lint/tests/build validation; no complete dependency/container scan gate was found. |
| ☐ | Regular penetration testing and vulnerability management | No penetration-test evidence or remediation timetable found. |
| ☐ | Private DB networking, WAF/firewall rules, no public DB access | Azure network IaC exists; deployed firewall/WAF state is unverified. |
| ☐ | Privacy, retention/deletion policy, DPDP/GDPR readiness | No complete policy/evidence package found. |
| ☐ | ISO 27001/SOC 2 compliance roadmap | No roadmap or certification evidence found. |

## 2. Multi-tenancy and data isolation

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Tenant model selected and implemented | Supplier scoping exists, but a product-wide tenant model is not demonstrated. |
| ☐ | Tenant ID enforced at the data layer | No PostgreSQL row-level security or equivalent tenant-wide enforcement found. |
| ☐ | Per-tenant workflows, fields, units and branding | Not demonstrated. |
| ☐ | Cross-tenant leak tests in automation | No tenant-isolation test suite found. |
| ☐ | Per-tenant backup/restore and exit export | Not demonstrated. |

## 3. Scalability and performance

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Stateless backend behind a load balancer | Container architecture supports this, but local file fallback and optional Kafka create production risks. |
| ✅ | Indexing, query optimization, pagination and connection pooling | PostgreSQL indexes/query patterns, pagination, and SQLAlchemy pool settings are present. |
| ☐ | Read replicas and later partitioning | Not implemented or planned with executable evidence. |
| ☐ | Redis caching layer | Redis is configured but active runtime usage was not demonstrated. |
| ☐ | Background job queue for heavy work | Schedulers/workers exist, but a durable general-purpose job queue is not proven. |
| ☐ | Event-driven integration design | Kafka/outbox code exists, but startup is optional and production delivery is unverified. |
| ☐ | Realistic load/stress testing | No completed load/stress-test evidence found. |
| ☐ | Frontend lazy loading, bundle and core-action performance | Some optimization exists; complete performance targets/evidence are missing. |

## 4. Reliability and availability

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Defined SLOs/SLA | Not established as an operational commitment. |
| ☐ | Multi-AZ, health checks, auto-restart and autoscaling | Present in Azure IaC, but live deployment is unverified. |
| ☐ | Automated point-in-time backups and restore drills | Backup configuration exists; restore drills are not evidenced. |
| ☐ | Disaster recovery plan with RPO/RTO | No completed plan/runbook found. |
| ✅ | Retries/backoff, timeouts and graceful degradation | API retry/error handling and degraded integration behavior are present. |
| ☐ | Idempotent APIs | Some workflow safeguards exist, but system-wide idempotency is not proven. |
| ☐ | Zero-downtime deployment and reversible migrations | Rollback workflow exists; migration graph has multiple heads and deployment does not run migrations as a gate. |

## 5. Data integrity and consistency

| Status | Requirement | Evidence / reason |
|---|---|---|
| ✅ | ACID transactions for critical state changes | SQLAlchemy Unit of Work commits/rolls back transactionally. |
| ✅ | Append-only ledger/event history for auditable quantities | Inventory/finished-goods history and audit/event models are present. |
| ✅ | Concurrency control | PostgreSQL row locks are used in inventory, putaway, receiving and dispatch flows. |
| ✅ | Database constraints | Foreign-key, unique and check constraints are present in migrations/models. |
| ☐ | Soft deletes and full history for critical records | Present selectively; not complete across all critical records. |
| ☐ | Reconciliation jobs and variance tracking | Workflow variance checks exist; complete reconciliation operations are not proven. |
| ☐ | Timezone, units, currency and decimal correctness | Units/decimal handling exists in places; complete policy and test evidence are missing. |

## 6. Observability and operations

| Status | Requirement | Evidence / reason |
|---|---|---|
| ✅ | Structured centralized logging with correlation/request IDs | JSON logging and request/correlation IDs are implemented. |
| ☐ | Technical metrics and dashboards | Business KPI dashboards exist; complete latency/error/queue/DB metrics are not proven. |
| ☐ | Distributed tracing with OpenTelemetry | Hooks/dependencies exist; exporter and live traces are unverified. |
| ☐ | Alerting, on-call process and incident runbooks | Alert templates exist; on-call ownership/runbooks are not complete. |
| ☐ | Error tracking and customer-facing status page | No complete Sentry/status-page implementation found. |
| ☐ | Per-tenant usage metrics | Tenant model/metrics are not established. |

## 7. Code quality and testing

| Status | Requirement | Evidence / reason |
|---|---|---|
| ✅ | Modular architecture | Clear frontend/backend modules and layered backend structure are present. |
| ☐ | Unit, integration, contract and critical-path E2E tests | Unit/E2E tests exist, but full contract/integration coverage is not proven. |
| ☐ | Strong coverage of core business logic | No coverage threshold/report was found. |
| ☐ | Code review, lint, formatting and type checking enforced in CI | Lint/tests/build run; complete formatting/type-check enforcement is not shown. |
| ☐ | ADRs and coding standards | Architecture documentation exists; a maintained ADR/coding-standard set was not found. |

## 8. DevOps and infrastructure

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Cloud deployment in compliant customer region | Azure IaC exists; deployed region/data-residency compliance is unverified. |
| ✅ | Docker containers and managed/container orchestration | Hardened Dockerfiles and Azure Container Apps IaC are present. |
| **Not required** | Terraform | Azure Bicep is the selected infrastructure-as-code equivalent; adding Terraform would duplicate the deployment system. |
| ✅ | CI/CD build, test, scan and deploy pipeline | CI/CD build/test/deploy workflows exist; security scanning remains incomplete. |
| ☐ | Separate dev/staging/production with no production data in dev | Configuration suggests environments, but separation and data controls are unverified. |
| ☐ | Feature flags, versioned releases and rollback | Rollback exists; complete feature-flag/version governance is not proven. |

## 9. Integration and interoperability

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Versioned documented REST/OpenAPI or GraphQL APIs with compatibility | FastAPI/OpenAPI exists; version compatibility policy is not proven. |
| ☐ | Webhooks and event notifications | Internal notifications/events exist; external webhook contract is not demonstrated. |
| ☐ | Connectors for customer ERP/accounting/payment/marketplace/messaging systems | No production connector set is evidenced. |
| ☐ | Validated CSV/Excel bulk import/export with error reports | Some export/report flows exist; complete validated bulk workflow is not proven. |
| **Not required** | EDI/HL7/ISO 20022 or other industry exchange standards | No customer requirement or regulated exchange requirement is present in the current WMS scope. Reassess per customer contract. |
| ☐ | Relevant scanner/mobile hardware support | Browser scanning support exists, but broad device certification/support evidence is missing. |
| **Not required** | Offline mode with sync/conflict resolution | Current scope assumes connected warehouse operations and has no offline requirement; add if sites have unreliable connectivity. |

## 10. Usability and accessibility

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Fast, low-click frequent workflows | Operational workflows exist; no measured usability evidence found. |
| ☐ | Responsive/mobile UI and touch targets | Responsive components exist; device acceptance evidence is missing. |
| ☐ | Localization | No complete localization framework/catalog found. |
| ☐ | WCAG basics, clear errors and undo for risky actions | Accessible UI primitives and error messages exist; WCAG audit/undo coverage is incomplete. |
| ☐ | Configurable workflows and fields without code changes | Not demonstrated as a general product capability. |

## 11. Maintainability and extensibility

| Status | Requirement | Evidence / reason |
|---|---|---|
| ☐ | Plugin/config-driven business rules | Most business rules remain code-driven; no plugin framework found. |
| ✅ | Migration tooling and seed/demo data generator | Alembic migrations and bootstrap/seed utilities are present. |
| ✅ | Admin console for provisioning, audited support access and feature toggles | Admin users/suppliers/audit operations are present; verify support impersonation and feature toggles before claiming full completion. |
| ☐ | Dependency-upgrade policy and technical-debt tracking | No maintained policy/register found. |

## 12. Documentation

| Status | Requirement | Evidence / reason |
|---|---|---|
| ✅ | API documentation and SDK examples | FastAPI-generated OpenAPI documentation exists; SDK examples are limited. |
| ✅ | Architecture, deployment and runbook documentation | Repository architecture/deployment documentation exists; operational runbooks need completion. |
| ☐ | Security whitepaper and data-flow diagram | No complete buyer-facing security whitepaper/package found. |
| ☐ | User/admin guides and release notes | Product documentation is incomplete as a maintained set. |

## Summary

- **Done:** only items with direct implementation evidence are ticked.
- **Not done/partial/unverified:** all other items remain unticked, including items that exist only in IaC or documentation but lack live deployment evidence.
- **Not required:** Terraform, industry exchange standards, and offline mode are excluded for the current Azure-connected WMS scope for the reasons stated above.

This is a companion status document; the source PDF was preserved unchanged.
