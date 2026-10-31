# Pawabase — Product Requirements Document

**Status:** Draft v1 · **Date:** 2026-10-30 · **Owner:** Product

---

## 1. Summary

Pawabase is a **product-backend platform**: the entire layer between a team's frontend and their infrastructure, delivered as one self-hosted, open-source system. It combines what buyers today assemble from four separate categories — a data-API platform (Directus), an identity provider (Clerk), a visual-automation builder (Buildship), and an API platform (versioning, keys, firewall, observability) — behind one SDK, one Studio, and one infrastructure-as-code pipeline.

**One-liner:** *Everything between your frontend and your database, as one product.*

We deliberately do **not** position as "another BaaS." The BaaS shelf (Supabase, Appwrite) frames the product as hosting-plus-primitives and hides its real differentiators: environments/versions/promotion, the flow engine, refusal-explaining observability, and Studio↔code parity.

## 2. Problem

Every product team rebuilds the same backend before building their product:

- **Auth** — sign-in, sessions, MFA, organizations, roles (else: Clerk/Auth0/Custom).
- **Data API** — CRUD with access rules, typed clients, over a database they own (else: Directus/PostgREST/custom).
- **Logic & automation** — multi-step server work, event reactions, schedules, webhooks (else: Buildship/Zapier/n8b/queues).
- **API operations** — versioning, environments, keys, firewall, traces, alarms (else: Kong/Datadog/glue).

The composite costs 4+ vendors, 4+ SDKs, glue code, divergent identities, and blind spots nobody owns ("why was this call refused?" crosses three systems). The alternative — building it in-house — costs the team it takes to build and run it.

**Pawabase replaces the composite with one connected system.**

## 3. Positioning & messaging

**Category:** Product-backend platform (never "BaaS").

**Headline:** Directus + Clerk + Buildship + an API platform — or Pawabase, where those are one connected system.

| Message | Proof point |
|---|---|
| One system, not four vendors | One client (`@pawabase/client`, Python twin), one identity across data/files/realtime/logic, one Activity view per request |
| Your database, your rules | Works on existing Postgres/SQLite; change events fire even for writes made outside Pawabase; row/field policies readable in plain conditions |
| Change things safely | Environments, promote, blueprints, versioned APIs (v1/v2 over the same data), IaC with `plan`/`validate`/`emulate` in CI |
| Know why, not just what | Every request trace includes the access-rule decision; jobs/flows/webhooks/mail share one retry-and-replay surface |
| Compliance-ready by design | DSR toolkit, append-only audit, field-level encryption, residency pinning — so customer apps can meet GDPR/HIPAA/SOC 2 obligations |

**Reassurance (secondary, never the headline):** self-hosted, open source, no lock-in.

## 4. Goals & success metrics

### Business goals

1. **Adoption:** self-hosted installs and Pawabase Cloud projects; top-of-funnel from the open-source repo.
2. **Activation:** a new project reaches "first record served to a signed-in user" in under 30 minutes.
3. **Retention:** weekly active Studio usage per project (definition + activity + observability surfaces).
4. **Compliance-driven conversion:** % of Cloud deals where SOC 2 / BAA / DSR tooling is cited in the buy decision.

### Product goals (measurable)

| Goal | Metric |
|---|---|
| Replace the composite | % of active projects using ≥3 pillars (data, auth, logic, automation) |
| Studio→code path works | % of projects with ≥1 IaC deploy after Studio-authored definitions |
| Safe change culture | # of promotes/releases per project per month; rollback usage |
| Trust in ops | % of refused requests whose rule decision is viewed in Activity without support contact |
| Compliance enablement | # of DSR exports/erasures executed per month; audit-log export usage |

### Non-goals

- Not a compliance certification body (we provide controls and evidence, the customer certifies their app).
- Not a hosting provider (runs on the customer's infra or Cloud; infrastructure is a detail).
- Not a low-code app builder (we build *backends*, not UIs — dashboards/status pages are data surfaces, not a form designer).
- Not a replacement for the customer's database (we sit beside/above it).

## 5. Personas

1. **Indie/full-stack developer** — wants launch in days; lives in Studio + SDK; allergic to glue code.
2. **Product engineer at a small team** — owns the backend; needs environments, IaC review flow, and observability to sleep at night.
3. **Platform/DevOps engineer** — adopts Pawabase org-wide; needs governance: scoped keys, secrets rotation, firewall, audit export, quotas, residency.
4. **Ops/support engineer** — lives in Activity; needs the why behind every failure and a retry button that works.
5. **Compliance owner (DPO / security lead)** — new. Needs DSR execution, audit evidence, retention enforcement, DPIA/ROPA artifacts, and a DPA/trust center to point auditors at.

## 6. Functional requirements (by pillar)

P0 = core promise, P1 = strong differentiator, P2 = depth.

### 6.1 Data

- **FR-D1 (P0)** Define tables/resources in Studio or IaC; instantly served as a validated REST API with policies.
- **FR-D2 (P0)** `pawabase.from("x")` query surface: filter, sort, relations, pagination; typed TS/Python clients generated from definitions.
- **FR-D3 (P0)** Server-enforced access rules (row/field level) evaluated per request identity; rules shared across data, storage, realtime.
- **FR-D4 (P1)** Works on existing Postgres/SQLite; change events emitted for out-of-band writes.
- **FR-D5 (P1)** Read-only-enforced SQL Studio with saved/shared queries.
- **FR-D6 (P2)** Import/export, migrations, backups & snapshots.

### 6.2 Auth

- **FR-A1 (P0)** Email/password, magic links, social providers, MFA, sessions/devices, lockout & attack protection.
- **FR-A2 (P0)** Organizations, roles, invitations; every request made *as the signed-in user*.
- **FR-A3 (P1)** Token profiles, user API keys, auth webhooks, sign-in activity, import/export.
- **FR-A4 (P1)** Machine identities: services and AI agents with their own roles, scoped keys and short-lived `client_credentials` tokens, distinguishable from people in tokens, policies and audit.
- **FR-A4 (P1)** Email templates and the mail delivery behind them are first-class (not "bring your own transactional mail").

### 6.3 Logic & automation

- **FR-L1 (P0)** Visual flow engine: steps, branches, SQL blocks, transactions; runs with the caller's identity; callable as `flows.run` or mounted as a custom route.
- **FR-L2 (P0)** Event subscriptions on record changes; inbound/outbound webhooks with retries and dead-letter; schedules; background jobs with replay.
- **FR-L3 (P1)** Mounted custom code with hot-reload for the cases flows don't cover.
- **FR-L4 (P2)** Flow run tracing inside Activity; template/sharing story for flows.

### 6.4 API platform

- **FR-P1 (P0)** Environments (dev/staging/prod + previews) with per-environment data, users, secrets, keys; definitions copied, never secrets.
- **FR-P2 (P1)** Versioned APIs: release an environment's definitions as v2/v3 alongside live v1 over the same data; promote between environments.
- **FR-P3 (P1)** Blueprints: export/import environment structure.
- **FR-P4 (P1)** API explorer + OpenAPI docs generated from definitions.
- **FR-P5 (P0)** Scoped, rotatable API keys with grace periods.
- **FR-P6 (P1)** Firewall: allow/block/log/rate-limit by address, country, path, header, key role; simulation mode; IP bans.
- **FR-P7 (P2)** Custom domains + routing; plan metering & quotas.

### 6.5 Studio, tools & parity

- **FR-S1 (P0)** Studio: search-first top bar; section sidebars mirroring docs; every definition editable in UI.
- **FR-S2 (P0)** IaC (`pawabase-iac`): describe the whole backend in code; `init/validate/plan/deploy/emulate/whoami`; GitHub Actions for validate-on-PR, deploy-on-merge; **merge mode never deletes what code doesn't mention**.
- **FR-S3 (P0)** Studio↔code parity: the same definition is identical data in both; `plan` shows zero diff when they match.
- **FR-S4 (P1)** Management client (definitions from scripts) and Admin client (users/orgs/sessions from trusted servers).

### 6.6 Operations

- **FR-O1 (P0)** Activity: requests/errors/bandwidth, jobs, flow runs, events, webhooks, mail, realtime, logs, alarms — one surface.
- **FR-O2 (P0)** Every request trace carries the access-rule decision (why a call was refused).
- **FR-O3 (P1)** Error grouping, alarms with thresholds, audit log export (CSV/JSONL).
- **FR-O4 (P2)** Status pages & incidents; secrets management with rotate/rollback.

### 6.7 Compliance enablement

Pawabase does not certify a customer's app. It provides the **controls, evidence and workflows** that let customers meet their own obligations — and gives Cloud a trust story competitors on this shelf lack. Two deployment postures:

- **Pawabase Cloud:** we pursue our own attestations (SOC 2, ISO 27001) and sign DPAs/BAA; customers inherit our controls for the platform layer and configure theirs for the app layer.
- **Self-hosted:** the customer inherits their own infrastructure's posture; Pawabase supplies the evidence tooling (audit, DSR, retention, encryption) that makes their audits pass.

#### Requirements

- **FR-C1 (P0) Data-subject request (DSR) toolkit.** Per-user, machine-readable export (JSON) covering all tables, files, mail history and derived data; erasure that propagates across tables, files, events, logs and cache with a completion report. Powers GDPR/CCPA/LGPD/POPIA access, portability and deletion rights from one screen: **Users → a user → Data requests**.
- **FR-C2 (P0) Append-only audit log.** Tamper-evident (hash-chained) record of every admin action, policy change, key operation, DSR execution and privileged data access; CSV/JSONL export with filters. This is the artifact auditors ask for first.
- **FR-C3 (P0) Encryption everywhere.** TLS in transit; at-rest encryption of the store; **field-level encryption** for columns marked sensitive (PII vault) with managed keys or customer KMS/BYOK.
- **FR-C4 (P1) Data residency.** Region pinning per project/environment with a published data-flow map; EU region for Cloud; self-hosted = customer picks the jurisdiction by where they run it.
- **FR-C5 (P1) Retention & lifecycle.** Per-table retention schedules with automated purge; legal-hold overrides that suspend deletion; TTL on logs and traces.
- **FR-C6 (P1) Consent & communications compliance.** Consent records per user (what, when, scope); unsubscribe enforcement in mail; sign-up age attestation and underage-account handling (GDPR-C/COPPA); audit trail of consent changes.
- **FR-C7 (P1) Trust center (Cloud).** Public trust page: SOC 2 Type II report (when issued), security whitepaper, DPA, subprocessor list, incident history, penetration-test summary. Self-hosted gets the same artifacts minus attestations.
- **FR-C8 (P1) HIPAA readiness (Cloud).** Business Associate Agreement; PHI-hardened defaults (audit everything, field-level encryption on by default for PHI-tagged tables, no-PHI-in-logs mode); access-control and audit documentation mapped to HIPAA §164.312 technical safeguards.
- **FR-C9 (P2) Accountability artifacts.** ROPA export generated from project definitions; DPIA templates; data-map diagram (definitions → flows → destinations incl. webhooks/mail).
- **FR-C10 (P2) Deep-assurance options.** Crypto-shredding so erased data is unrecoverable in backups; FIPS-validated crypto providers; air-gapped/offline mode with zero external calls.

#### Compliance matrix (what the user's app needs → what Pawabase provides)

| Framework / need | The user's obligation | Pawabase control |
|---|---|---|
| **GDPR / UK GDPR** | Lawful basis, DSRs (access/rectify/erase/portability), breach notice in 72h, DPIA | FR-C1 DSR toolkit; FR-C2 audit + request logs for breach forensics; FR-C9 DPIA/ROPA; FR-C4 residency |
| **CCPA / CPRA** | Know/delete/correct/opt-out of sale, service-provider DPAs | FR-C1 (know/delete/correct), FR-C7 DPA, no data sale by default, subprocessor transparency |
| **LGPD / POPIA / PIPL** | Same DSR pattern + localization (PIPL) | FR-C1 + FR-C4 residency/self-host |
| **HIPAA** | Technical safeguards, audit controls, BAA with processors | FR-C2 audit, FR-C3 field encryption, FR-C8 BAA + PHI defaults |
| **SOC 2 (customer's own)** | Access control, change management, monitoring evidence | FR-C2 audit log, FR-S2 IaC change history, FR-O1 monitoring; Cloud: inherit our SOC 2 (FR-C7) |
| **PCI DSS** | Keep card data out of scope | Never store PAN; flows call payment providers with tokenized payloads; documented scope-reduction guide |
| **COPPA / age gates** | Verifiable parental consent, underage handling | FR-C6 age attestation, consent records, underage account flags |
| **CAN-SPAM / CASL / ePrivacy** | Consent-based sending, working unsubscribe, sender identity | FR-C6 consent + enforced unsubscribe in mail |
| **WCAG 2.2 AA** | Accessible product surfaces | Studio, dashboards and status pages meet AA |

## 7. User stories (representative)

- *As an indie dev*, I define a `tasks` table, turn on email sign-in, and ship a live-updating task list from a browser with no server of my own — in one sitting.
- *As a product engineer*, I build a flow in Studio on `development`, then recreate it in IaC and use `plan` to prove the diff is empty before moving it into the repo.
- *As an ops engineer*, I open a 500 in Activity, see the exact rule that refused the request and the failing job, and replay the job after fixing it — without leaving the page.
- *As a platform engineer*, I scope a key to read-only on one environment, set rotation with grace, and rate-limit `/auth/*` — all without a ticket to another team.
- *As a DPO*, a user emails "delete everything you have on me." I find the user, run erasure, and download the completion report for the audit file — in minutes, across every table, file and email.

## 8. UX principles (binding)

1. **Flat and ruled:** borders and fills, no shadows/elevations; one dark theme.
2. **One action language:** white primary with amber baseline; semantic tones (green/yellow/red/blue) only where they mean state; amber = brand accent (see `web/DESIGN.md`).
3. **Figures without boxes:** metrics/tables read as ruled strips, not tiles.
4. **Every refusal explains itself:** errors carry `requestId`; Activity shows the decision.
5. **Studio and code never diverge** in what they can express.
6. **Compliance is a workflow, not a doc:** every control in §6.7 is executable in Studio, not a PDF of advice.

## 9. Release phasing

| Phase | Scope |
|---|---|
| **v1.0 — The composite** | Data + Auth + Storage + Realtime (FR-D1–D3, FR-A1–A2, keys) — credible replacement for the data+auth half of the stack |
| **v1.1 — The logic layer** | Flows, routes, events, webhooks, schedules, jobs (FR-L1–L2) |
| **v1.2 — Safe change** | Environments, promote, versions, blueprints, IaC GA (FR-P1–P3, FR-S2–S3) |
| **v1.3 — Operations** | Firewall GA, Activity depth, alarms, audit, status pages (FR-P5–P6, FR-O2–O4) |
| **v1.4 — Trust** | DSR toolkit GA, tamper-evident audit, field-level encryption, retention (FR-C1–C3, FR-C5); Cloud trust center (FR-C7); SOC 2 Type I → II in progress |
| **v1.5 — Regulated industries** | HIPAA/BAA (FR-C8), residency pinning (FR-C4), consent management (FR-C6), ROPA/DPIA (FR-C9) |

(Where a capability already exists in-tree — DSR, audit export, secrets rotation — "phase" means hardening, evidence quality, docs and marketing readiness, not net-new build.)

## 10. Risks & open questions

| Risk | Mitigation |
|---|---|
| "BaaS" gravity pulls messaging back | Enforce category language in all copy; comparison page leads with the composite |
| Breadth → shallow pillars | Pillar depth gates: a pillar ships only when its Studio, code, and docs paths all work |
| Self-hosted support burden | Blueprints + `emulate` + health/status endpoints; Cloud as the managed path |
| Compliance promises outrun attestations | Ship tooling (v1.4) before claiming certifications; trust center shows report status honestly; SOC 2 audit starts only when Cloud controls freeze |
| DSR erasure vs. backups/legal hold | Crypto-shredding (FR-C10) and legal-hold semantics defined before v1.4 GA |
| Regional infra cost for residency | Start with one EU region; expand on demand |

**Open questions**

1. Pricing/bundling per pillar vs. per project — needed before Cloud GA push.
2. Realtime delivery guarantees (ordering, presence scale) — define SLA language.
3. Multi-region/gateway fleet story — v1.3+ decision.
4. Whether public dashboards/status pages become a separate surface (marketing sites) or stay in Studio.
5. SOC 2 scope: Pawabase Cloud only, or also a "compliance edition" artifact bundle for self-hosted enterprise?
6. BYOK/KMS: which providers first (AWS KMS, Vault, Cloud KMS)?

## 11. Appendix — vocabulary

Say **product-backend platform**, **one connected system**, **definitions** (not "schema"), **environments & versions**, **Activity**, **compliance-ready** (never "compliant" — the customer certifies their app). Avoid: "BaaS", "backend-as-a-service", "Firebase alternative", "no-code".
