# Pawabase Complete Feature Inventory

> Code-audited reference for the Pawabase server and Studio. This is an implementation inventory, not a marketing feature list.

**Audit date:** 31 October 2026
**Repository:** `pawabase`  
**Scope:** public APIs, management APIs, Studio workflows, runtime services, deployment controls, and important limits/exclusions.

## 1. How to read this document

Pawabase is a self-hosted backend-as-a-service built on Sillo. A project contains isolated environments; each environment can expose authentication, generated REST APIs, object storage, realtime channels, flows, events, webhooks, mail, and public dashboards. Studio is the management UI over the same platform APIs.

Capability labels used below:

- **Public API** — intended for an application or application user.
- **Management API / Studio** — requires management access and is intended for project operators.
- **Internal** — service-to-service or fleet-operation surface, not an application API.
- **Configuration** — installation- or environment-level behavior rather than a callable feature.
- **Conditional** — available only when its provider, driver, policy, or configuration is enabled.

The inventory follows implemented routes, models, engines, and Studio controls. Where a UI exposes a convenience operation over an existing API, both are described but not counted as separate backend products.

## 2. Product and environment model

### 2.1 Projects and environments

- Create, list, inspect, update, and delete environments.
- Isolate API keys, JWT signing, definitions, data sources, storage, policies, users, secrets, usage, and operational records by environment.
- Create expiring preview environments and delete them explicitly.
- Read environment runtime health and resource usage.
- Create one or more new environments from a blueprint, or export an existing environment as a reusable blueprint.
- Reload mounted code without restarting the whole installation.
- Promote definitions between environments.
- Configure environment-specific infrastructure, including database and storage overrides.
- Enforce installation limits for total environments and per-project plan limits.

### 2.2 Environment definitions

Definitions are the declarative application surface. They include:

- Resources and their generated operations.
- Custom routes.
- Flows and triggers.
- Reusable schemas.
- Data transformers.
- Named policies.
- Storage buckets.
- Mail templates.
- Event subscriptions.
- Outbound webhooks.
- Inbound hooks.
- Schedules.

Definitions can be edited directly, versioned through releases, exported in blueprints, promoted, and validated before activation.

### 2.3 API credentials

- Create publishable keys for anonymous/browser-safe access.
- Create secret/service keys for trusted server access.
- Scope keys to their environment and allowed capabilities.
- Set key expiry.
- List and inspect keys without re-exposing stored secrets unnecessarily.
- Rotate a key with an optional grace period.
- Revoke a key immediately.
- Limit the number of API keys per environment.
- Cache successful key resolution for edge performance, with bounded stale use if revalidation is temporarily unavailable.

### 2.4 Secrets

- List secret names and metadata without returning their plaintext values.
- Create or replace secret values.
- Add metadata and rotation reminders.
- Rotate a secret while retaining a rollback version.
- Roll back to the preceding value.
- Delete a secret.
- Resolve secrets inside flows without including the value in flow traces.

## 3. Edge gateway and request security

### 3.1 Request routing

- Route public traffic by API key, verified custom hostname, or environment embedded in a keyless route.
- Expose public families under `/auth/v1`, `/rest/v1`, `/storage/v1`, `/flows/v1`, `/hooks/v1`, `/realtime/v1`, `/docs/v1`, and `/dashboards/v1`.
- Expose management operations under `/platform/v1`.
- Provide liveness and readiness checks.
- Attach or propagate request IDs.
- Reject unsupported HTTP methods before application dispatch.
- Maintain a registry of callable API routes.

### 3.2 CORS, hosts, and proxy handling

- Set installation-wide CORS origins.
- Narrow browser origins per environment/key configuration.
- Handle preflight requests.
- Restrict served hosts.
- Trust forwarded client information only from configured proxies.
- Select the client address from a configured `X-Forwarded-For` hop.
- Read a proxy-provided country header only from trusted proxies.

### 3.3 Request protection and quotas

- Limit request body size.
- Limit storage upload size separately from general body size.
- Apply global request rate limits over a configurable window.
- Enforce daily and monthly request quotas.
- Reserve quota counters in batches to reduce shared-store contention.
- Limit active connections.
- Limit users, environments, and API keys at installation level.
- Put an environment in maintenance mode with a message and `Retry-After` behavior.
- Allow privileged maintenance bypass where configured.
- Add standard security response headers.
- Strip client-supplied internal `X-Pawabase-*` context headers before trusted context is created.

### 3.4 Web application firewall

- Apply firewall checks to public environment traffic, including keyless hook, documentation, storage file, and signed-link routes.
- Add ordered rules with `allow`, `block`, `log`, or `rate_limit` actions.
- Enable or disable individual rules.
- Run a rule in `enforce` or `simulate` mode.
- Match request facts such as IP/network, method, path, host, query, headers, parameters, country, credential role, key ID, and content length.
- Combine structured conditions with `all` or `any` logic.
- Expire a rule at a chosen time.
- Attach operator notes to rules.
- Reorder rules; first matching enforced allow/block decides.
- Configure rate-limit requests, window, grouping key, and optional temporary ban duration.
- Configure managed attack-signature sets as off, log, or block.
- Configure automatic IP bans based on error activity.
- Add manual IPv4/IPv6 address or network bans, permanent or expiring.
- Lift bans and inspect hit counts.
- Let an explicit enforced allow rule override an IP ban.
- Record firewall events and aggregated rule hits asynchronously.
- Inspect firewall statistics and event history.
- Dry-run a synthetic request through the rule set and view its decision trace.
- Share rate counters through Redis when configured; otherwise use process-local counters.

## 4. Authentication and identity

### 4.1 Sign-up and sign-in

- Read public authentication settings needed to render a client.
- Register a user when sign-up is enabled.
- Restrict registration to invitations.
- Require email verification.
- Apply allowed-domain and blocked-domain rules.
- Test an address against domain restrictions in Studio.
- Assign configured default roles at registration.
- Sign in with password credentials.
- Refresh an access token with a refresh token.
- Exchange supported external credentials for a Pawabase session.
- Request and verify a passwordless magic link.
- Start and complete hosted sign-in and sign-up flows.
- Discover the identity provider associated with a sign-in address/domain.
- Require configured legal acceptance and persist the accepted consent version in user application metadata.

### 4.2 Tokens and sessions

- Issue environment-specific access and refresh tokens.
- Configure access-token and refresh-token lifetimes.
- Rotate refresh tokens.
- Detect refresh-token family reuse and revoke the compromised family.
- Enforce a maximum number of active sessions per user and end the oldest sessions when needed.
- Log out the current session only.
- Log out all sessions.
- Log out all sessions except the current session.
- List a user's sessions.
- End a selected session remotely.
- Revoke every session for a user from the admin surface.
- View sign-in history.
- Bind authorization context to authentication assurance level (AAL).

### 4.3 Password policy and recovery

- Configure minimum password length.
- Require character classes and a minimum count of distinct characters.
- Select a basic or strict common-password policy.
- Reject passwords containing personal data.
- Prevent reuse through password history.
- Expire passwords after a maximum age.
- Check breached passwords through the Have I Been Pwned range API when enabled, with configured fail-open behavior.
- Configure account lockout threshold and lock duration.
- View and unlock locked users.
- Inspect failed sign-in activity.
- Request and confirm a password reset.
- Configure recovery-token lifetime.
- Optionally revoke existing sessions after recovery.
- Send a recovery notification email.
- Serve hosted recovery and reset pages.

### 4.4 Email verification and email changes

- Request and confirm initial email verification.
- Request and confirm password reset verification.
- Confirm an email-address change.
- Generate hosted confirmation links and pages.
- Map each authentication message type to a selected mail template.
- Supply template variables for confirmation link, email, project, and brand data.

### 4.5 Multi-factor authentication

- Enable or disable MFA globally.
- Enroll a TOTP authenticator.
- Complete TOTP enrollment and confirm TOTP challenges.
- Enroll email-code MFA.
- Send and confirm email MFA challenges.
- Generate backup/recovery codes.
- Configure the number of recovery codes from 4 to 20.
- Regenerate recovery codes.
- Disable an MFA factor.
- Reset a user's MFA factors administratively.
- Read MFA enrollment and challenge status.
- Require MFA for selected roles/groups, with a configurable grace period.
- Use AAL2-aware policies to protect sensitive operations.
- View enrolled and unenrolled users in Studio.

### 4.6 OAuth, linked identities, SAML, and OIDC

- Start and complete OAuth provider sign-in.
- Use shipped providers supplied through the OAuth integration layer.
- Configure custom OAuth providers.
- Link an external identity to an existing user.
- Unlink an external identity.
- Configure SAML 2.0 federation, including entity ID, SSO URL, certificate, trusted email behavior, attribute mapping, and metadata.
- Serve SAML metadata and accept assertion-consumer callbacks.
- Configure generic OIDC federation from issuer/discovery URL, client ID, and secret reference.
- Route users to a federation provider by email domain.
- Restrict a provider to configured domains.
- Use provider secrets through `secret://` references rather than embedding plaintext configuration.

### 4.7 Hosted authentication pages and branding

- Serve built-in sign-in, sign-up, MFA, forgot-password, magic-link, and reset-password pages.
- Preview hosted page source from Studio.
- Configure product/brand name, primary color, and logo.
- Select a public-bucket logo for hosted pages.
- Preview branded sign-in UI.
- Configure the primary site URL.
- Allow additional redirect URL prefixes.
- Configure privacy-policy and terms-of-service links.
- Require legal acceptance in hosted pages and API sign-up.

### 4.8 Users and profile administration

- Read and update the current user's profile.
- Search and paginate the user directory.
- Create a user administratively.
- Inspect one user.
- Update identity attributes, disable/enable the account, mark email verified, and unlock the account.
- Delete a user.
- Purge users in bulk using supported administrative criteria.
- View user authentication events and aggregate auth statistics.
- Inspect the authorization context Pawabase would construct for a user.
- Grant or revoke direct permissions.
- Configure standard and custom user attributes.
- Define attribute type, allowed options, length/range constraints, and help text.
- Mark attributes admin-editable only.
- Include selected attributes as token claims.

### 4.9 User API keys and devices

- Let a signed-in user list, create, and revoke personal API keys.
- Prefix personal keys with `pbu_` and use them as the owning user alongside the project key.
- Scope personal keys.
- Limit personal-key count and maximum lifetime.
- Disable all personal keys automatically when their owner is disabled.
- Let administrators list and revoke all or per-user personal keys.
- Track devices used by a user.
- Notify on a new device when enabled.
- Remember successful MFA on a device for a configured period.
- Limit remembered devices and evict least-recently-used records.
- Let users and administrators list or forget devices.

### 4.9a Machine identities (services and AI agents)

- Create `service` and `agent` machines with their own roles and permissions, optionally inside an organization.
- Give each machine several `pbm_` keys, each with optional scopes (which only narrow) and an expiry.
- Sign in with the OAuth `client_credentials` grant (`POST /auth/v1/token`) for a short-lived token, or send the key as a bearer credential.
- Mark every token with `actor = {type: "machine", kind, name}`; policies read `$auth.actor_type` and `$auth.actor`.
- Refuse machine tokens on routes meant for people (profile, sessions, MFA, devices, personal keys).
- Limit machines per environment, keys per machine, key lifetime and token lifetime through `directory.machines`.
- Disable a machine to stop all its keys; revoke keys one by one; emit `machine.*` events.

### 4.10 Identity transfer

- Export identity data for backup or migration.
- Import in merge or replace mode.
- Preserve user IDs.
- Transfer password hashes, roles, linked providers, MFA state, organization/team memberships, and related identity records.
- Keep runtime sessions and secret API-key values outside identity transfer.

## AI gateway, MCP, and vector search

### Model Context Protocol (MCP)

- Manage Pawabase from ChatGPT, Codex, Claude, and other MCP clients through Streamable HTTP at `/mcp/v1` or local stdio with `pawabase-server mcp`.
- Support MCP `initialize`, `ping`, `tools/list`, `tools/call`, notifications, protocol-version negotiation, JSON responses, and read-only/destructive tool annotations; HTTP is stateless and deliberately has no SSE stream or server-managed session.
- Expose 27 tools for environments, resource definitions and migrations, records and bulk import, full-text search, tables and SQL, all declarative definition kinds, flows, policies, users, API keys, and arbitrary management endpoints.
- Route every tool through the existing management API in-process rather than duplicating its validation, migration, quota, side-effect, or audit behavior.
- Authenticate HTTP with an environment-scoped secret API key in `apikey` or `Authorization: Bearer`; refuse publishable keys, cross-environment access, and generic-request escapes. Local stdio has trusted installation authority like the administrative CLI.
- Validate HTTP protocol versions and browser origins. Disable HTTP MCP with `PAWABASE_MCP_ENABLED=false`; explicitly launched stdio remains available.
- Provide production/development container commands and client setup in `docs/mcp.md`.

### AI gateway

- Connect providers: OpenAI, Anthropic, Google Gemini, Mistral, Groq, and any OpenAI-compatible server. Keys are sealed per environment and never returned.
- Expose models under names apps ask for (`chat`, `embed`), with a model's provider, defaults (system prompt, temperature…), prices and a fallback model.
- One OpenAI-compatible API at `/ai/v1`: `chat/completions` (streaming, tools, JSON mode), `embeddings`, `models`. Anthropic is translated both ways.
- Per-model access policy (servers only by default, signed-in users, anyone, or a named policy); secret keys always pass.
- Per-call log with tokens, latency and cost; never the prompt or the answer. Usage by model over a day, week or month.
- Refuses private addresses for OpenAI-compatible providers unless allowed (SSRF guard).
- Studio: AI → Models, Providers (with the providers' real logos), Playground, Usage & logs, Vector search, and a "use it from your app" page.

### Vector search

- A `vector` field type (1–16,000 dimensions) on PostgreSQL with pgvector, enabled in each project's database by the data-plane agent.
- Automatic embeddings: a field can name an embedding model and the text fields to embed; vectors are made on create and re-made when those fields change.
- `POST /rest/v1/<resource>/similar`: nearest neighbours by text or vector, cosine / L2 / inner-product distance, `max_distance`, filters, and the list operation's access rule.
- HNSW and IVFFlat indexes (with a distance metric) declared like any other index.
- Backfill for existing records; vectors left out of responses unless asked for.
- Flow blocks: Ask a model, Embed text, Search by meaning, Answer from my data.
- Clear, blocking message when the database has no pgvector.

## 5. Authorization, roles, and organizations

### 5.1 Roles and permissions

- Create, list, update, and delete roles.
- Define named permissions and attach them to roles.
- Grant or revoke permissions directly on a user.
- Evaluate role and permission shorthands in policies.
- Use service, credential kind, OAuth scope, and AAL checks in authorization.

### 5.2 Policy engine

- Attach a policy independently to list, get, create, update, and delete operations.
- Define reusable named policies.
- Define inline JSON policies.
- Register Python policies in mounted code.
- Access `auth`, `record`, `input`, `request`, `env`, and credential context.
- Compose rules with `all`, `any`, and `not`.
- Compare values with `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains`, `starts_with`, `ends_with`, and `matches`.
- Test unary conditions such as `exists`, `truthy`, and `empty`.
- Use shorthands for authenticated user, role, permission, owner, service credential, credential kind, scope, and AAL.
- Resolve context paths with `$path`, force literals with `$$literal`, and use `$now`.
- Push safe equality constraints into SQL where possible.
- Recheck residual rules per row when they cannot be represented safely in SQL.
- Re-evaluate relevant body/record conditions on writes.
- Prevent relation expansion from bypassing the target resource's own read policy.

### 5.3 Organizations, teams, and invitations

- Create, list, inspect, update, and delete organizations.
- List members and their roles.
- Change a member's organization role.
- Remove a member.
- Leave an organization.
- Invite a user by email.
- List, revoke, resend, and accept invitations.
- Create and list teams inside an organization.
- Add and remove team members.
- Perform organization and membership operations through both user-facing and admin surfaces.

## 6. Database, resources, and generated REST APIs

### 6.1 Supported data sources and isolation

- Use SQLite, PostgreSQL, or MySQL application databases.
- Configure per-environment database connections.
- Isolate PostgreSQL environments by schema or dedicated login role, depending on deployment configuration.
- Tune connection pools and PostgreSQL prepared-statement caching.
- Instrument database operations as request spans without logging bound secret values.

### 6.2 Resource definition

- Map a resource to a database table.
- Choose a primary-key field.
- Generate ULID, UUID, or integer IDs.
- Define `string`, `text`, `integer`, `number`, `boolean`, `datetime`, `date`, `uuid`, `ulid`, `email`, `url`, `json`, `array`, `object`, and `ref` fields.
- Mark fields required, nullable, read-only, or write-only.
- Set defaults and enumerated values.
- Set string length, numeric range, and regular-expression constraints.
- Add descriptions and examples to generated schemas.
- Mark fields indexed or unique.
- Nest arrays and objects and reference reusable schemas.
- Reject unknown input fields.
- Enable timestamps.
- Configure an owner field and automatically assign the authenticated owner on creation.
- Define `belongs_to` and `has_many` relations.
- Configure resource indexes.
- Add resource tags.
- Configure cache TTL, per-resource rate limit, emitted events, realtime publication, and change capture.
- Attach output transformers.

### 6.3 Generated REST operations

- Enable list, get, create, update, and delete independently; an operation is unavailable until enabled.
- Apply a separate authorization policy to each operation.
- List records with page/per-page pagination, up to 200 records per page.
- Filter fields with `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `like`, `ilike`, `in`, `nin`, `is`, and `isnot`.
- Treat a bare filter value as equality.
- Sort on multiple fields and use a leading `-` for descending order.
- Search configured text fields with `?q=` when `operations.list.search.fields` is set; asking for search on a resource without it is a 400.
- Match on PostgreSQL with `to_tsvector`/`websearch_to_tsquery` over the concatenated fields (phrases, `AND`/`OR`, negation), ordered by `ts_rank` relevance unless an explicit sort is given.
- Match on SQLite and MySQL with case-insensitive substring search: every term (quotes keep a phrase together) must appear in at least one searchable field, with LIKE wildcards escaped.
- Push the search match into the same SQL as filters and policy pushdown, so permissions, pagination, and totals stay correct with no separate index to synchronize.
- Reject unknown or non-text search fields, search on non-list operations, and over-long queries at definition or request time.
- Project selected fields.
- Expand permitted relations.
- Read one record by primary key.
- Create a validated record.
- Patch an existing record.
- Delete an existing record.
- Return generated metadata and totals when the applied policy permits a reliable count.
- Suppress an exact total when residual per-row policy evaluation makes it misleading.
- Cache policy-aware reads using authentication-sensitive keys.
- Invalidate affected caches after writes.
- Emit configured resource events and realtime changes after writes.

### 6.4 Schemas and transformation

- Define reusable validation schemas.
- Compile resource input/output schemas to runtime validators.
- Generate OpenAPI schemas from the same definitions.
- Omit fields, pick fields, set templated values, and rename fields in transformers.
- Convert result keys to camel case or snake case.
- Use inline, stored, or registered Python transformers.

### 6.5 Generated documentation and client typing

- Serve environment OpenAPI documentation.
- Serve Atlas/API reference views.
- Generate a compiled environment OpenAPI document.
- Generate per-resource OpenAPI details.
- Generate TypeScript and Python types from active definitions.
- Include field constraints, operation availability, and read/write shape differences in generated contracts.

### 6.6 Studio table and row tools

- View a database overview.
- List managed and unmanaged tables.
- Inspect table columns, keys, and indexes.
- Browse resource or raw table rows.
- Search rows from the table browser over the resource's configured search fields (the same `?q=` match as the public list route), and configure those fields on the table's Access tab.
- Insert, edit, and delete rows.
- Export rows.
- Import records.
- Drop a table with an explicit management operation.
- Migrate a selected resource table.

### 6.7 SQL editor safety and saved queries

- Run exactly one parsed query, data change, schema change, or supported inspect command at a time.
- Support query parameters rather than requiring value interpolation.
- Require an explicit `allow_write` flag before executing a write.
- Identify destructive/removal statements for additional UI warning behavior.
- Run PostgreSQL reads in a database-enforced read-only transaction.
- Run MySQL reads in a read-only transaction and roll it back.
- Use a SQLite authorizer to deny writes, attached databases, unsafe pragmas, and dangerous functions on the read path.
- Reject connection and transaction-control commands.
- Apply a query timeout.
- Record management audit details for writes.
- Create, list, update, and delete saved queries.

### 6.8 Schema migration and drift management

- Plan a migration without applying it.
- Apply a migration after inspecting the plan.
- Create missing resource tables and columns.
- Change supported field definitions.
- Rename fields.
- Park dropped columns/tables so a migration can be reversed where the driver permits.
- Keep ordered up/down statements in migration history.
- List migration history.
- Roll back a migration.
- Purge retired schema artifacts after the recovery window.
- Discover tables created outside Pawabase.
- Import/adopt unmanaged tables.
- Detect declared-versus-actual schema drift.
- Acknowledge intentional drift.
- Declare single or composite indexes.
- Create unique and partial indexes.
- Configure index method, operators, and safe structured `where` conditions.
- Inspect externally-created indexes.
- Drop an external index while retaining enough definition for rollback when discoverable.

### 6.9 Change capture

- Capture writes made outside the generated REST layer on supported databases.
- Feed captured changes into an outbox.
- Convert captured changes into resource events and realtime messages.
- Support PostgreSQL and SQLite capture paths where configured.

## 7. Object storage

### 7.1 Bucket lifecycle and rules

- Create a bucket through environment definitions.
- Update bucket configuration.
- Delete a bucket definition.
- Mark a bucket public for unauthenticated reads.
- Attach separate read, write/upload, list, update/replace, and delete policies.
- Restrict accepted MIME types, including wildcard types such as `image/*`.
- Set a per-object byte limit.
- Enable or disable signed downloads.
- Enable or disable signed uploads.
- Enable image transformation.
- Set cache max-age for delivered objects.
- Store objects using local filesystem, S3-compatible, or in-memory drivers.
- Override the installation storage driver per environment.

### 7.2 Upload and replacement

- Upload a raw request body with `PUT`.
- Upload multipart form data.
- Use the `POST` multipart compatibility alias.
- Normalize and validate object keys.
- Reject unsafe traversal-style keys.
- Detect content type rather than trusting only a filename.
- Enforce bucket MIME-type rules.
- Enforce bucket object-size, environment upload-size, and request-body limits.
- Treat a new upload and replacement as different actions so distinct policies can apply.
- Return stored metadata and a stable gateway URL.
- Invalidate derived image variants when the source object is replaced.

### 7.3 Download and delivery

- Download an object with an authenticated/policy-checked object route.
- Download through a stable keyless gateway URL containing environment, bucket, and key.
- Download through a temporary share token.
- Support the legacy signed-download route.
- Serve `GET` and metadata-only `HEAD` requests.
- Honor byte-range requests.
- Return ETags and conditional-cache validators.
- Gzip compress eligible text content.
- Apply safe inline versus attachment content disposition.
- Force download when requested or when content should not render inline.
- Send configurable `Cache-Control` max-age.
- Accept an optional bearer identity on the stable gateway route so private-object policies can still be evaluated.

### 7.4 Listing and metadata

- List buckets with name, visibility, accepted types, and byte limit.
- List objects by prefix.
- Paginate with a cursor.
- Select a result limit up to 1,000 objects.
- Return object key, size, content type, timestamp, ETag, and custom metadata.
- Return common prefixes for folder-like navigation.
- Hide internal folder marker objects from normal listings.
- Inspect one object's metadata, visibility, and stable gateway URL in Studio.

### 7.5 Object management in Studio

- Upload an object with management authority while bypassing application-user policies.
- Replace object contents.
- Delete an object.
- Move or rename an object.
- Create an empty logical folder using an internal marker.
- Delete an empty logical folder.
- Browse folder prefixes.
- Generate a signed link.
- List, create, and revoke share links.
- Revoke links automatically when their target is deleted or moved.

### 7.6 Signed URLs

- Sign a `GET` download.
- Sign a `PUT` upload.
- Choose expiry from 1 second through 7 days.
- Constrain a signed upload's content type.
- Constrain a signed upload's maximum bytes.
- Refuse signing when the bucket disables that signed action.
- Validate signature, method, expiry, environment, bucket, key, and constraints on use.

### 7.7 Share links

- Create a random share token without storing the raw token directly.
- Encrypt/hash token material at rest.
- Grant `view`, `download`, or both permissions.
- Set an expiry from 60 seconds through 365 days.
- Add an operator-facing label.
- Track hit count and last-used time.
- Report active, expired, and revoked state.
- Revoke a link explicitly.
- Deliver the shared object without exposing a project API key.

### 7.8 Image transformations

- Resize by width (`width`/`w`) and height (`height`/`h`).
- Use `contain`, `cover`, or `fill` fitting.
- Set output quality (`quality`/`q`).
- Request `webp`, `avif`, `jpeg`, `png`, or automatic format (`format`/`f`).
- Select automatic output using the request `Accept` header.
- Rotate an image.
- Crop with `x`, `y`, `w`, and `h` coordinates.
- Apply EXIF orientation before transformation.
- Preserve aspect ratio when appropriate.
- Bound source bytes, output bytes, dimensions, pixel count, execution time, and transformation concurrency.
- Cache derived variants.
- Invalidate cached variants on replace, move, or delete.
- Evaluate the original object's read policy before returning a derived image.

## 8. Realtime

### 8.1 Transports and protocol

- Connect through WebSocket at `/realtime/v1/socket`.
- Subscribe at connection time through server-sent events at `/realtime/v1/sse`.
- Publish through an HTTP endpoint.
- Read presence through HTTP.
- Read recent history through HTTP.
- Send WebSocket `ping`, `auth`, `subscribe`, `unsubscribe`, `publish`, `presence`, and `history` messages.
- Receive acknowledgements correlated by client `ref`.
- Re-authenticate a live connection and automatically leave channels no longer permitted.
- Resume/replay messages newer than a supplied sequence (`since`).
- Receive presence state on subscription and presence diffs afterward.

### 8.2 Channel authorization and configuration

- Match channels with glob patterns.
- Use templated private patterns such as `user:{{ auth.user_id }}`.
- Apply separate subscribe and publish policies.
- Enable or disable presence per rule.
- Choose per-rule replay history depth, capped at 1,000.
- Set the channel kind to public, private, presence, protected, ephemeral, or durable.
- Persist durable channel history across process restarts.
- Set per-rule durable retention or use the installation default.
- Enable or disable all client publishing.
- Configure a default channel policy.
- Create, list, update, and delete channel rules in Studio.

### 8.3 Delivery, presence, and scale

- Publish named events with arbitrary validated JSON payloads.
- Enforce channel/event naming rules.
- Deduplicate client publications using client message IDs.
- Retain an in-memory replay backlog bounded by bytes.
- Fan messages out across instances through Redis when configured.
- Track member metadata and a unique presence reference.
- Replicate presence join/leave diffs across instances.
- Heartbeat instances and sweep presence left behind by a failed instance.
- Generate `realtime.message` events that can trigger flows.
- Publish resource changes to configured realtime channels.
- Bound channels per connection, message size, payload size, presence size, history, connections per environment, and connections per identity.
- Apply per-connection message rate and burst limits.
- Close abusive connections after repeated strikes.
- Prevent slow clients from stalling the whole channel.

### 8.4 Realtime operations

- View realtime summary statistics.
- Inspect active channels, subscribers, presence, and recent history.
- Inspect active connections and activity.
- Disconnect a selected connection.
- Refresh/revalidate active authorization configuration.
- Drain an instance before removal or deployment.

## 9. Flows and automation

### 9.1 Flow definition and execution

- Build a directed node/edge flow graph in Studio.
- Validate graph structure and block configuration before saving/running.
- Enable or disable a flow.
- Invoke a flow directly by name over HTTP.
- Invoke a flow manually from Studio with test input and auth context.
- Trigger a flow from HTTP, resource changes, events, realtime messages, schedules, jobs, inbound webhooks, or manual execution.
- Template values from flow input, authentication, variables, prior steps, environment values, settings, and secrets.
- Record runs optionally.
- Set a flow timeout up to the runtime maximum of 900 seconds.
- Inspect run history, per-step trace, outputs, timing, and failures.
- Call one flow from another.
- Queue a flow for later execution.

### 9.2 Complete built-in block catalog

| Area | Blocks and atomic behavior |
|---|---|
| Triggers | `trigger.http`, `trigger.event`, `trigger.schedule`, `trigger.resource`, `trigger.webhook`, `trigger.realtime`, `trigger.job`, `trigger.manual` |
| Branching/control | `control.if`, `control.switch`, `control.foreach`, `control.while`, `control.set`, `control.merge`, `control.noop`, `control.delay`, `control.stop` |
| Resilience | `control.retry` with attempts/backoff; `control.timeout`; delay capped at 300 seconds |
| Auth/policy | `auth.require`, `auth.user`, `auth.lookup`, `policy.check` |
| Resources | `resource.list`, `resource.get`, `resource.create`, `resource.update`, `resource.delete` |
| SQL/transactions | `db.query` for parameterized, database-enforced read-only SQL; `db.transaction` for atomic grouped resource writes |
| Cache | `cache.get` with hit/miss paths, `cache.set` with TTL/tags, `cache.delete`, `cache.invalidate` by tags |
| Events and jobs | `event.emit`, `queue.flow` with delay/queue, `flow.call` |
| Realtime | `realtime.publish` |
| Storage | `storage.put`, `storage.read`, `storage.signed_url`, `storage.delete` |
| Mail/integrations | `mail.send`, `http.request`, `webhook.send`, `secret.get`; outbound HTTP exposes a failure branch and secret values are hidden from traces |
| Response/diagnostics | `log.write`, `metric.increment`, `response.return`, `error.raise` |
| Shape/template | `transform.map`, `transform.template`, `transform.pick`, `transform.rename` |
| Validation/JSON | `validate.schema` with invalid branch, `json.parse`, `json.stringify` |
| Math | `math.calculate`: add, subtract, multiply, divide, round, min, max, sum, average |
| IDs/crypto/time | `util.id` for UUID/token; `crypto.hash` for SHA-256, SHA-512, HMAC-SHA256; `time.now` for ISO/date/Unix with offset |
| Collections | `transform.filter`, `transform.sort`, `transform.group`, `transform.unique`, `transform.summarize`, `transform.batch`, `transform.flatten`, `transform.slice` |

### 9.3 Schedules and workers

- Define one-off or recurring scheduled flow execution.
- Configure timezone-aware schedules.
- Choose overlap behavior (`allow` or `skip`).
- Configure catch-up behavior after scheduler downtime.
- Run a schedule immediately from Studio.
- Record scheduler and worker last-seen status.
- Elect/operate a leading scheduler for singleton maintenance tasks.

### 9.4 Jobs, retries, and dead work

- Queue background jobs.
- Route work to named queues.
- Delay execution.
- Retry using configured retry policies and backoff.
- List jobs and inspect one job's payload, attempts, timing, result, and failure.
- Retry or replay one job.
- Retry or replay jobs in bulk.
- List failed/dead jobs.
- Dismiss a failed job from the operations queue.
- View queue depth and worker state.

## 10. Events, hooks, and webhooks

### 10.1 Events

- Publish an application event through the management test surface.
- Emit events from resource writes, flows, realtime, jobs, and platform subsystems.
- List events and inspect payload/metadata.
- Connect events to subscriptions and flows.
- View an event graph showing producers and consumers.
- Apply environment event quotas/retention where configured.

### 10.2 Inbound hooks

- Define a stable inbound URL by environment and slug.
- Receive third-party webhook requests without a project API key.
- Validate configured hook secret/signature behavior.
- Convert inbound payloads into events or flow input.
- Inspect/copy the inbound URL in Studio.

### 10.3 Outbound webhooks

- Define endpoint, subscribed event patterns, secret, and delivery settings.
- Sign deliveries.
- Record delivery request/response status, attempts, and errors.
- Retry with configured policy/backoff.
- List and inspect delivery history.
- Redeliver one delivery.
- Redeliver selected deliveries in bulk.
- Send a test delivery.
- Disable imported outbound webhooks when applying a blueprint, preventing accidental calls from a new environment.

## 11. Cache

- Read, set, and delete cached values from flows.
- Set TTL.
- Associate cache entries with tags.
- Invalidate by tag.
- Cache generated resource responses with auth-aware keys.
- Invalidate resource caches after data writes.
- Inspect cache statistics in Studio.
- Trigger management tag invalidation.
- Use Redis for shared cache/counters where configured, with supported local behavior otherwise.

## 12. Mail

### 12.1 Delivery configuration

- Configure SMTP host, port, TLS/security, username, password secret, default sender, reply-to, and permitted senders.
- Show where each effective mail setting came from (installation, environment, or default provenance).
- Test the SMTP connection.
- Send a test message.
- Configure authentication emails to use published templates.

### 12.2 Template library

- Create and edit a template with name, subject, preheader, HTML, plain text, and visual design document.
- Organize templates by category, tags, and folder.
- Favorite templates.
- Keep draft, published, and archived status.
- Publish a draft as a new immutable version with a change note.
- List and inspect versions.
- Restore an older version into the working draft.
- Rename a template.
- Duplicate a template.
- Export rendered HTML.
- Copy rendered HTML.
- Import HTML either as editable blocks or as a preserved raw HTML block.
- Preview desktop and mobile output.
- Render with sample variable values.
- Detect variables used but not declared.
- Track template usage.

### 12.3 Visual email editor

- Edit paragraphs, H1/H2/H3 headings, bold/italic/links, bulleted lists, numbered lists, and block quotes.
- Insert uploaded or remotely-linked images with alt text, width, alignment, link, and corner radius.
- Insert buttons with text or variable label, URL, alignment, colors, radius, padding, and full-width option.
- Insert dividers with color, thickness, and spacing.
- Insert adjustable spacers.
- Build two- or three-column responsive layouts with gap and vertical alignment.
- Add colored/padded/rounded sections.
- Insert `{{ variable }}` nodes with fallback/sample values.
- Conditionally show a group of blocks.
- Repeat a group of blocks for every item in a list.
- Insert raw HTML.
- Insert saved header, footer, signature, or general blocks.
- Search and insert blocks with slash commands.
- Insert variables with `{{` suggestions.
- Drag/reorder blocks, undo, redo, and use keyboard shortcuts.
- Upload editor images into a managed public image bucket.
- Run editor checks before publishing.

### 12.4 Starters and Mail Kit

- Start from prebuilt templates for welcome/onboarding, email verification, password reset, magic link, one-time code, team invitation, security alert, payment receipt, invoice, subscription update, trial reminder, order confirmation, product notification, announcement/marketing, and other bundled lifecycle layouts.
- Configure brand font, text, heading, link, page background, content background, accent, button text, border, content width, radius, and logo.
- Maintain reusable color palettes.
- Maintain reusable headers, footers, signatures, and saved content blocks.
- Maintain template folders.

### 12.5 Compose, schedule, and inspect

- Compose an ad-hoc message to direct addresses or searched environment users.
- Add To, Cc, and Bcc recipients.
- Set subject and preheader.
- Use the same visual editor and variables as templates.
- Add attachments.
- Send immediately or schedule delivery.
- Render a template with supplied variables before sending.
- Record queued, sent, delivered/accepted, failed, retried, cancelled, and suppressed activity as supported by the transport.
- List mail activity and inspect one delivery.
- Retry a failed delivery.
- Cancel a scheduled/queued delivery.
- View aggregate delivery statistics.

## 13. Releases, branches, and API lifecycle

### 13.1 Branches and revisions

- List definition branches.
- Create a branch from existing definitions.
- Maintain a draft on a branch.
- Create immutable revisions.
- Inspect revision history and contents.
- Merge a branch.
- Delete a branch when permitted.

### 13.2 API versions and releases

- Create named API versions from revisions.
- Patch version metadata/state where supported.
- Compare versions for compatibility.
- Detect removed resources, removed fields, field-type changes, new required fields, changed operation policies, and route additions/removals.
- Create a release from a validated API version.
- Activate a release atomically.
- List releases and deployments.
- Roll back an API version/release to a prior compatible state.
- Audit release and activation actions.

## 14. Backups, snapshots, and blueprints

### 14.1 Selective backup and restore

- Export definitions, settings, users/identity, and data as selectable parts.
- Preserve record and identity IDs.
- Include a checksum.
- Download the backup archive.
- Restore in merge or replace mode.
- Cap a backup at the configured maximum row count (250,000 in the implementation default).
- Validate backup structure/checksum before applying it.

Backups intentionally do **not** contain API-key secret material, environment secret values, stored object bytes, live sessions, request logs, or job history. Infrastructure credentials/configuration remain deployment concerns.

### 14.2 Stored snapshots

- List snapshots.
- Create a snapshot immediately.
- Store compressed snapshots in the internal `_backups` object area.
- Rename or annotate a snapshot.
- Pin a snapshot so retention does not remove it.
- Verify stored bytes and document checksums.
- Download a snapshot.
- Restore a snapshot.
- Delete a snapshot.
- Configure hourly, daily, or weekly scheduling.
- Configure retention by count and/or age.
- Apply scheduled-snapshot retention only to unpinned scheduled snapshots.
- Record snapshot status and errors.

### 14.3 Blueprints

- Export reusable, non-sensitive environment structure.
- Include definitions, roles, non-sensitive auth/settings, and optional sample data.
- Validate a blueprint before applying it.
- Create one or multiple environments from a blueprint.
- Load sample data only where explicitly requested/supported.
- Exclude API keys, secrets, inbound/outbound webhook secrets, OAuth client secrets, infrastructure credentials, users, and sessions.
- Disable outbound webhooks after import until an operator reviews them.

## 15. Networking and domains

- List custom domains.
- Add a custom domain to an environment.
- Return required DNS proof/target information.
- Verify domain ownership/configuration.
- Refresh verified-domain routing periodically.
- Delete a custom domain.
- Route an environment by verified host without requiring the environment slug in the URL.
- Keep TLS termination/certificate provisioning with the configured front proxy or hosting layer.

## 16. Dashboards

- Create, list, inspect, update, and delete dashboards.
- Build multiple pages with unique IDs and paths.
- Add full-, half-, or third-width widgets.
- Add a metric widget using count, sum, average, minimum, or maximum.
- Add a table widget with selected columns, filters, and sorting.
- Add a bar or line chart grouped by a resource field and aggregate.
- Add a kanban board grouped by a field; dragging a card updates that field.
- Add a create or update form.
- Select form fields and bind an update form's record ID to a route/query parameter.
- Apply `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `like`, and `ilike` widget filters.
- Validate page IDs/paths, widget IDs/types, widths, bindings, aggregate requirements, and form mode before publish.
- Publish or unpublish a dashboard.
- Serve a published dashboard at `/dashboards/v1/{env}/{slug}`.
- Perform dashboard reads/writes through the environment's normal generated resource API.
- Enforce the resource's existing list/create/update policy rather than granting dashboard-specific data access.
- Support light/dark browser preference in the public renderer.

## 17. Observability and operations

### 17.1 Request observability

- Record request ID, route, method, status, duration, environment, identity/credential role, cache outcome, error, and correlated work.
- Search persisted request history.
- Inspect a request trace and waterfall.
- Rank routes by traffic, latency, and failures.
- Inspect a route's detailed metrics.
- Group application errors.
- Measure bandwidth and transfer volume.
- Apply configurable request-history retention.

### 17.2 Logs, metrics, and alarms

- Search structured logs.
- List the metrics catalog.
- Query metric series over time.
- Create, list, update, and delete alarms.
- Evaluate an alarm immediately.
- Send a test alarm email.
- View alarm evaluation history.
- View global alarm events.
- Increment custom metrics from flows.
- Write structured diagnostic logs from flows.

### 17.3 Service and capacity views

- View an environment/project operational overview.
- View database, storage, auth, jobs, realtime, mail, and automation health indicators.
- View resource/plan usage.
- View system health and capacity.
- Receive operational advisor findings.
- View runtime topology and gateway fleet state.
- View worker and scheduler heartbeat/last-seen data.
- View service-level health used by automation tools.

### 17.4 Audit log

- Record management-plane changes with actor, action, target, environment, time, and details.
- Search/filter audit entries.
- Export audit records as CSV.
- Export audit records as JSON Lines.
- Apply configurable audit retention (365 days by default; zero keeps all records).

### 17.5 Gateway fleet operations

- List gateway instances.
- Inspect internal gateway request/usage statistics.
- Mark an instance draining so it stops taking new long-lived traffic.
- Allow a grace period for existing realtime connections.
- Remove a dead/drained instance from the registry.

## 18. Public status pages and incidents

- Configure an environment status page.
- Publish component health and overall state.
- Create an incident.
- Add chronological incident updates.
- Update incident severity/state/content.
- Resolve an incident.
- Delete an incident.
- Probe configured components on a schedule.
- Serve installation status at `/status`.
- Serve an environment-specific status page at `/status/{env}`.

## 19. Studio user experience

- Navigate environment overview, usage, definitions, database, tables, storage, flows, events, jobs, webhooks, realtime, mail, dashboards, releases, backups, networking, status, keys, secrets, users, auth settings, firewall, observability, and system topology.
- Use dedicated detail screens for flow runs, jobs, requests, routes, errors, bandwidth, realtime health, audit records, and event/webhook delivery.
- Copy environment URLs, keys, hook URLs, storage URLs, and generated examples where displayed.
- Preview and validate configurations before applying high-impact operations.
- Surface configuration provenance for effective environment and mail settings.
- Display service health, quotas, warnings, and recent activity on overview screens.
- Use management APIs rather than direct database access for normal Studio operations.

## 20. Deployment and extensibility

- Run the API/runtime and Studio as the two primary services.
- Use mounted Python code for custom routes, policies, transformers, and runtime extensions.
- Reload mounted code from the management API.
- Use Docker/development mount configuration supplied in `infra/`.
- Use local storage by default on a fresh self-hosted installation.
- Configure S3-compatible object storage endpoints and public endpoints.
- Configure Redis for shared rate counters, cache, realtime fan-out, and multi-instance behavior.
- Run with SQLite for a small/local installation or PostgreSQL/MySQL application data as configured.
- Operate managed runtime agents that poll signed control-plane instructions and report results.
- Sign and verify internal service context so public callers cannot forge trusted identity.

## 21. Plan metering and limits

The quota system can meter or cap:

- API keys.
- Outbound webhooks.
- Inbound hooks.
- Scheduled jobs.
- Environments.
- Backups/snapshots.
- Active users.
- Monthly active users.
- Authentication sessions per user.
- MFA factors per user.
- Authentication providers.
- Flow runs per month.
- Stored object bytes.
- Upload bytes.
- Database bytes.
- Realtime channels.
- Daily/monthly edge requests.

Usage includes gauge-style measurements (for current bytes/counts) and period counters (for monthly activity). Exact limits depend on the installation/project plan rather than being universal product constants.

## 22. Explicit boundaries and non-features

- **Search is dialect-native, with no separate index.** PostgreSQL gets ranked full-text search; SQLite and MySQL get case-insensitive substring matching. There is no typo tolerance, highlight snippets, or external search engine integration yet.
- **Stored object bytes are not part of environment backups.** Back up the underlying local/S3 storage separately.
- **Secrets and raw API-key values are intentionally excluded from backups and blueprints.** They must be re-provisioned.
- **Dashboards do not bypass resource policies.** A public dashboard is only as public as the resources it reads and writes.
- **Realtime channel labels are not all behavioral modes.** Only `durable` currently changes persistence behavior; other kinds are descriptive/default-setting labels.
- **SSE is subscribe-only.** Publishing, presence updates, and interactive protocol operations use WebSocket or HTTP.
- **The flow SQL query block is read-only.** Writes use resource blocks or an explicit transaction block.
- **The SQL Studio can write only after explicit opt-in.** Read queries receive database-level read-only enforcement.
- **Custom domains assume external TLS/proxy support.** Pawabase verifies and routes domains; it is not itself a general certificate authority.
- **Functions are not a current product area.** Automation is implemented through flows, mounted code, jobs, events, and custom routes.
- **Cloud account/billing administration is outside this repository's core self-hosted runtime feature surface.**
- **Compatibility endpoints may remain without representing a separate feature**, such as multipart upload aliases and legacy signed storage paths.

## 23. Primary implementation map

Use these paths as the starting points when verifying or extending a capability:

| Area | Main implementation sources |
|---|---|
| Product architecture | `README.md`, `ARCHITECTURE.md` |
| Route registration | `pawabase_server/routes/` |
| Edge, keys, quotas, firewall | `pawabase_server/edge/`, `pawabase_server/core/firewall.py`, `pawabase_server/projects/quotas.py` |
| Identity/auth/organizations | `pawabase_server/identity/`, `pawabase_server/routes/identity/` |
| Resources, SQL, schema, indexes | `pawabase_server/data/`, `pawabase_server/routes/data/`, `pawabase_server/routes/platform/data.py`, `pawabase_server/routes/platform/schema.py` |
| Policies and validation | `pawabase_server/policies/`, `pawabase_server/core/schemas.py` |
| Storage, transforms, shares | `pawabase_server/routes/data/storage.py`, `pawabase_server/infra/storage/`, `pawabase_server/policies/storage.py` |
| Realtime | `pawabase_server/realtime/`, `pawabase_server/routes/realtime/`, `pawabase_server/routes/platform/realtime_channels.py` |
| Flows and block catalog | `pawabase_server/flows/`, `pawabase_server/routes/data/invoke.py`, `pawabase_server/routes/platform/automation.py` |
| Events/jobs/schedules/webhooks | `pawabase_server/automation/`, `pawabase_server/routes/platform/automation.py` |
| Mail | `pawabase_server/routes/platform/mail.py`, `pawabase_server/infra/mail.py`, `studio/frontend/src/pages/Env/mail/` |
| Releases | `pawabase_server/environments/releases.py`, `pawabase_server/db/models/releases.py`, `pawabase_server/routes/platform/releases.py` |
| Backups and blueprints | `pawabase_server/backup/`, `pawabase_server/environments/blueprints.py`, `pawabase_server/routes/platform/backups.py`, `pawabase_server/routes/platform/environments.py` |
| Dashboards | `pawabase_server/dashboards/`, `pawabase_server/routes/platform/dashboards.py`, `pawabase_server/routes/public/dashboards.py` |
| Observability and operations | `pawabase_server/observability/`, `pawabase_server/routes/platform/insights.py`, `pawabase_server/routes/platform/operations.py` |
| Studio pages | `studio/frontend/src/pages/` |
| Installation settings | `pawabase_server/settings.py` |
| Tests and behavioral examples | `tests/` |

## 24. Audit maintenance checklist

When Pawabase changes, update this inventory by checking:

1. New or removed route decorators under `pawabase_server/routes/`.
2. New definition types, model fields, drivers, or settings.
3. New flow blocks registered under `pawabase_server/flows/blocks/`.
4. New Studio pages or controls that expose previously-internal behavior.
5. Database migrations that introduce durable product state.
6. Tests that document limits, compatibility paths, or failure behavior.
7. Any feature whose UI exists but whose route/engine has been removed or renamed.
