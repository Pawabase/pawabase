# Changelog

Notable changes to the instance. The format follows [Keep a Changelog](https://keepachangelog.com).

## Unreleased

- **Functions are part of every project.** Write JavaScript or TypeScript and it runs in your project, each call in a sandbox of its own, at `/functions/v1/<name>` for your apps, for signed-in people (with a role, if you say so) or for anyone. In Studio, Functions has an editor, a place to try code before deploying it, runs with their logs, and variables for keys. Each function has an overview with how to call it, and its last 30 versions are kept: any of them can be read and deployed again.
  - **Packages from npm**, installed when you deploy, from the code's imports. Versions stay the same until you change them.
  - **Events**: a function runs when a row is added, changed or deleted, when someone signs up, or on an event your code sends. **Schedules**: by a cron expression, or every so many seconds. Work that fails is tried again, and kept with its error if it never succeeds. A function cannot start itself for ever.
  - **The project from inside a function**: `user`, `pawabase` (the client as whoever called, under their policies), `can()` to ask a policy, and `cache`, `emit()` and `queue()`. `admin` (past every policy) and `sql` are off until you allow them for the function. The code never holds a key.
- **Webhooks, both ways**, at `/webhooks/v1` and on a page of their own in Studio. They are part of the Functions service, so a project without Functions has none.
  - **Outgoing**: events sent to other servers, signed as [Standard Webhooks](https://www.standardwebhooks.com) (`webhook-id`, `webhook-timestamp`, `webhook-signature`), with headers of your own if you want them. Every try is kept with its answer. What fails is tried again for hours, and an address that has been dead for three days is turned off. A signing secret can be changed with the old one still valid for a day.
  - **Incoming**: an address for Stripe, Paystack, GitHub, Shopify, Slack, any Standard Webhooks sender, or your own signature or token. The signature is checked, a message that comes twice is noticed, and it is saved before it is answered. Then it can run a function, which is tried again if it fails.
- **Runs, for schedules, events and webhooks alike.** Every try is kept with what it logged or was answered, with a chart of what ran and failed. A run can be **replayed**, as it was or with other data; so can the ones you pick, or all that failed. A replay is a new run linked to the old one, so history is never overwritten. One that waits for its next try can be tried now or stopped. A schedule has a page with its next times, and says when it was skipped and why.
- **Flows are gone, and Flowrun with them.** Functions do that work now: code that runs on a request, an event or a schedule, and signed webhooks to other servers. Custom routes and event subscriptions went too; functions take their place. A project that has flows **loses them when it is updated**: nothing is carried over to functions. What Flowrun kept stays in the database, in the `flows` schema, and nothing uses it.
- Payments ask a **function** before a checkout starts (`before_start_function`), where they asked a flow.
- `PAWABASE_OFF` in `.env` is the one place that says which parts a project runs without, for compose, for `docker/vm` and for the all-in-one image. `docker/compose/without-functions.yml` is new.
- Backups, restores and the move to Postgres take functions along, with their triggers, values and webhooks.
- **Go back to any minute.** A project's own server can keep every change of its database, on Postgres and on SQLite, and take it back to a moment in the last days (`docker/vm/recovery.sh`). The past is rebuilt beside the running project, which is away only while the two change places, and a restore can be undone. In Studio it is on the Backups page; on Pawabase Cloud it comes with the paid plans. It is a new image, `recovery`, that runs only where it is on.
- An import from Supabase or Appwrite that stopped half way says so and can be started again.

## 1.5.0: sign-in email through Cloud (2026-12-26)

`pawabase` 1.5.0; `idhub` 1.4.0. The other parts did not change.

- **Pawabase's own sign-in email can go through Pawabase Cloud**, so a project's server never holds the credentials. `PUT /platform/v1/mail` takes `{"kind": "cloud", "url", "from"}`, from the platform's admin token only; the auth service then sends each message there with its own key, and Cloud keeps the limits. A provider saved in Studio still comes first and is not limited, and an instance you run yourself keeps `AUTH_SMTP_*` and `AUTH_SENDLY_KEY`.
- Sign-in email that could not be sent is tried five times over about 13 minutes, instead of four over 3.

## 1.4.0: from SQLite to Postgres (2026-12-25)

`pawabase` and `studio` 1.4.0; `deploy` 1.3.0; `tablo` 1.2.0. The other parts did not change.

- **A project on SQLite can move to Postgres.** Everything goes along: tables, users and passwords, files, flows, settings and logs. Both sides are compared, row by row, before Postgres is used, and if anything fails the project starts on SQLite as before. Addresses and keys stay the same. In the all-in-one image start the same volume with `PAWABASE_DB=postgres` and `PAWABASE_MOVE=yes`; a server run with `docker/vm` has `move.sh`. Views and triggers are not moved: they are SQL written for SQLite.
- `python -m tablo.database.move check --from /data/sqlite` says beforehand what Postgres would refuse. It replaces `tablo.database.copy_cli`, which copied only the project's own tables.
- **`docker/vm/backup.sh` makes a server's backup on the server** and sends it to a signed address, for projects on SQLite and on Postgres, and puts one back.
- **Studio on Pawabase Cloud has Settings, Compute**: the server a project runs on, its other sizes and disks, and the move to Postgres.

## 1.3.0: plans (2026-12-25)

`pawabase`, `idhub` and `studio` 1.3.0; `control`, `flowrun`, `logs` and `storage_api` 1.2.0; `mail` 1.1.0. `tablo`, `realtime`, `gateway` and `deploy` did not change. An instance you run yourself has no plan, and nothing here limits it.

- **A project can be on a plan.** `PUT /platform/v1/plan` takes the plan's name, its limits and the parts it leaves out. Only the instance's admin token may set it; a secret key may read it, with the month's active users beside it.
- **Fixed: a project's owner could change its limits.** `project_limits` could be written through the sign-in settings. It is now read-only there, and comes from the plan. Limits saved in the settings before this no longer apply.
- **Analytics by plan.** `analytics_days` is how far back analytics goes, and `log_days` how long requests and log lines are kept. A plan can leave out audience figures, unusual activity, query performance, network, dashboards, database engine figures, alerts and request traces. The API answers 403 `plan_needed`; Studio says so on the page and does not ask for them.
- A plan can also leave out enterprise sign-in, custom domains, the audit log, and hiding "Powered by Pawabase". Connections, domains and alerts made before keep working.
- **Studio says that Pawabase's own mail is for testing**, on the sign-in Email page and in Mail: add your own provider before you go live.
- **Usage counts monthly active users and stored files.** `GET /storage/v1/manage/storage-used` answers the second.

## 1.2.0: every part (2026-12-25)

`pawabase`, `deploy`, `idhub` and `studio` 1.2.0; `tablo`, `storage_api`, `realtime`, `flowrun`, `control`, `logs` and `gateway` 1.1.0; `mail` 1.0.0, its first release. On a compose server `idhub`, `tablo`, `flowrun`, `control` and `gateway` need `deploy` 1.2.0 first.

- **Studio makes far fewer requests.** A page's reads travel together in one `POST /studio/api/batch`, answered one by one as each is known, and a reload opens from what the tab already holds. What two parts of a page both need is asked for once, and every service's chart comes from one `GET /logs/v1/overview?each=1`. Pages refresh two to three times less often, together, not at all in a hidden tab, and four times less often after five minutes without a key or pointer. The overview no longer reads `/overview` and `/analytics`, which it did not show.
- **Drift is gone.** Studio no longer asks whether tables still match their definitions, the notifications no longer mention it, and `GET /rest/v1/manage/schema/drift` is removed. With it went a database connection each data process kept open to listen for schema changes, and the event trigger behind it (a database made before this keeps the trigger, which does nothing now). Database, Migrations still shows each table's state and the changes waiting.
- **An instance's own Studio no longer goes through the project's gateway.** Its calls go to Studio's own server, which hands them to `control` and `logs` inside the instance, so they cost the gateway nothing and need no CORS. Only the realtime console's socket still uses the gateway. `STUDIO_CONTROL_URL` and `STUDIO_LOGS_URL` say where the services are when they are somewhere else. Studio on Pawabase Cloud still calls the project's address, with the fewer requests above, and browsers now remember the gateway's CORS answer for two hours instead of ten minutes.
- **Studio's overview lists your apps' recent requests**, not Studio's own.
- **Mail is a service of its own**, `mail` on port 33917, with its own database schema, version and releases. It was part of `control`. It is optional and nothing needs it: with it off or down, the API, sign-in, files, realtime, flows, secrets, domains, integrations and Studio keep working. A flow step that sends an email then fails and says Mail is turned off.
- **Leave Mail out** with `PAWABASE_OFF=mail` in the all-in-one image, or `PAWABASE_STACKS=without-mail` with separate containers. Studio then hides Mail, its analytics and its flow block.
- Addresses did not change: `/mail/v1` goes to the new service, and `/mail/v1/manage/secrets`, `/domains` and `/integrations` still go to `control`.
- **Moving to it.** `bin/pawabase up` and the all-in-one image add the two new values (`MAIL_DB_PASSWORD`, `MAIL_SERVICE_KEY`) and move the templates, the mail log and the saved provider to the new schema. On SQLite they are not moved: set the provider and templates up again. A server Pawabase Cloud made before this has no key for Mail and runs without it.
- What your apps' email is sent with by default is set with `MAIL_SMTP_*` and `MAIL_SENDER`, or `MAIL_SENDLY_KEY` and `MAIL_SENDLY_FROM`.
- idhub's `IDHUB_MAIL_URL` and `IDHUB_MAIL_KEY` are now `IDHUB_CONTROL_URL` and `IDHUB_CONTROL_KEY`: they were always control's.
- **Fixed: a mail template could be read without a key** at `GET /mail/v1/templates/<name>`. It needs a secret key.
- **Sign-in email is sent by the auth service itself**, with credentials and limits of its own, no longer through Mail. It takes an SMTP server or a Sendly key from Studio, from Pawabase Cloud, or from `AUTH_SMTP_*`, `AUTH_SENDLY_KEY` and `AUTH_MAIL_*`. Sign-ups and resets no longer wait for it: a message is queued, tried up to four times, and kept without its text for 30 days in a log. **A provider set up in Mail is not used for sign-in email any more: add it again under Users & sign-in, Email.**
- **Limits on sign-in email.** `PUT /platform/v1/mail` sets Pawabase's credentials and how many emails an hour and a month they may send. Only the instance's admin token may call it, so a project's owner can see the limit but not raise it. A project's own provider is not limited.
- **Studio: Users & sign-in has an Email page**: who sends, a test, the wording of each of the nine messages, and what went out. It replaces choosing a Mail template for them: a chosen template is dropped, and that message goes back to Pawabase's wording until you write your own.
- **Flows do less work around each step.** A step that reads or writes a table is one trip to the database instead of six to eight: table definitions are kept for 2 seconds (a new table is found at once), and the connection is no longer prepared and reset each time. Runs are counted and saved to the history together, up to a quarter of a second after the caller was answered (`FLOWRUN_RUN_RECORD_DELAY`; 0 saves each run first, as before). A process that is killed loses the history of that moment, not what the flow did. An event a flow emits is taken in once instead of twice. On 2 CPUs, a flow that writes to several tables ran about 50% more often, for about a quarter less CPU each.
- **Fixed: flows writing on Postgres at the same moment.** About 20 flow writes at once could wait on each other until they timed out, and `resource.increment` could lose changes, so a stock counter could be oversold. An increment is now one statement in the database.
- **Fixed: an event could run its flows twice.** An event emitted by a flow reached the queue twice, and with more than one process both copies could run. Each event is now queued once.
- A route's or schema's field with `min` or `max` is refused with the right names (`minimum`, `maximum`). They were ignored before.
- **Fixed: Studio's SQL editor on Postgres.** It answered "SQL cannot be confined to this environment", because the data service was not allowed to make the role the editor runs as, and PgBouncer would not have let that role in. Existing projects are repaired when the all-in-one image starts, and on compose servers by the `deploy` release, `start.sh` or `bin/pawabase up`. A compose server needs both `tablo` and `deploy`.
- **Postgres no longer logs every query.** With separate containers it wrote each one to a file, and the logs service stored them in the same database: most of a project's disk after a few days. It now logs queries slower than 500 ms (`PG_LOG_MIN_DURATION`), without the values sent, and no longer logs each connection.
- **Postgres's log files are limited to a day.** The one file it wrote was never emptied. Existing servers get both changes when the `db` container is created again, which an update does not do; the old `postgres.json` can be deleted after that.
- **SQLite**: a project can run on SQLite files instead of Postgres, for small and free projects. The all-in-one image takes `PAWABASE_DB=sqlite`; each schema is a file in `/data/sqlite`. Logs, traffic and analytics work there too, in a file of their own that keeps a day of single requests and log lines and holds at most 200 MB (`LOGS_DAYS`, `LOGS_MAX_MB`). Vector fields, change capture and the Postgres server's own figures still need Postgres: the API refuses them with `needs_postgres`, and Studio says so where each one is. Compose instances stay on Postgres.
- **One process on small servers**: at the `tiny` size the all-in-one image runs its seven services in one process. With SQLite on 1 CPU the services use 179 MB instead of 497 MB, and the instance starts in 11 seconds instead of 23. `PAWABASE_SHARED=0` gives each service its own process again.
- **Shared processes up to 4 CPUs**: the all-in-one image now runs one process per CPU, each serving everything, so a busy data API can use every CPU instead of only its own share. On 2 CPUs and 2 GB with Postgres: about 50% more creates a second, reads about the same, and 140 to 190 MB less memory. A process that stops is replaced while the others keep answering. `PAWABASE_SHARED` sets how many; above 4 CPUs, and on servers running compose, services keep processes of their own.
- **Cloud servers on SQLite**: a server with `PAWABASE_DB=sqlite` in its `.env` runs the all-in-one image as one container, so a project fits a 1 GB server. `start.sh`, `rollout.sh` and `deploy.sh` handle it: the container is replaced on an update (the project is away while it starts) and the old version is put back if the new one does not come up. Needs `deploy` and `pawabase` releases after 1.1.
- **Lists count only when asked** (changes the API): `GET /rest/v1/<table>` answers `total` when the page shows where the records end, and otherwise `null`. Add `count=true` to get it on every page; it costs a second query. Update the SDKs with it: `count()` in an older one fails on a table with more than one match.
- `PAWABASE_OFF` can also leave out `flowrun`. A part left out is not shown as down on the status page, and its pages in Studio say it is turned off.
- **Studio: Flowrun has one link in the sidebar.** Flows, schedules, events, routes and webhooks are in its second sidebar. A project without `flowrun` does not show it in the sidebar, search or the guide. Realtime and Mail moved to Build. Addresses did not change.
- **Studio: every service has an analytics page of its own.** Data API shows tables, reads and writes; Sign-in shows who got in, who was refused and why; Storage shows what fills the space; Realtime shows connections and whether messages arrive; FLOWRUN shows which flows take the time and what starts them; Mail shows whether it arrives. New management routes behind them: `/auth/v1/manage/insights`, `/storage/v1/manage/storage-insights`, `/flows/v1/manage/flow-insights`, and `/v1/breakdown/routes` on the log service. Realtime's figures over time begin when the new version starts.
- **Mail has its own analytics page.** It shows how much was sent, delivered, opened and clicked, why messages did not arrive, which templates and senders they came from, where they went, how long they waited, and the addresses that keep failing. Deliveries, opens and clicks need a provider that reports them, such as Sendly. The figures come from the new `GET /mail/v1/manage/mail/insights`, which replaces `/mail/stats`.
- **Mail's overview says what is wrong and what to do.** Sent mail can be filtered by result, sender, template and period, and search covers every message instead of the newest 2,000. A message shows when it was delivered, opened or bounced.
- **Fixed: mail counts.** A message the provider confirmed as delivered was no longer counted as sent on the Mail page, and one that bounced or was marked as spam counted as sent in Analytics.
- **Fixed: Mail's Setup page never finished loading**, and saving a mail provider failed. The page now reads and saves `/mail/provider`; a saved key is kept by the server and never shown again, also where the key is the login too (Postmark). The sender name and reply address set for Pawabase's own mail are now used.
- **Fixed: token profiles could not be saved** in Studio's sign-in settings.
- **Studio: the marketplace and the old character are gone.** Pawabase Cloud no longer has a marketplace, so `marketplace` is no longer among the features the control service reports. Pawa is shown as the Pawabase mark; the character's pictures and the unused badge pictures were removed.
- **Studio: a tidier foot to the sidebar.** Your name is one plain row, lined up with the links above it. Your email and the theme switch are in its menu, which has fewer headings.
- **Studio: Functions is in the sidebar, marked Soon.** Its page says it is coming; nothing runs yet.
- **Studio: Agents replaces MCP server.** Pick your agent (Claude Code, Codex, OpenCode, Cursor and others), copy one command, and sign in through the browser with your Pawabase account. There is no token to make. The page lists the connected agents, with a way to disconnect each, and every call they make. The address changed from `/mcp` to `/agents`. Needs a Pawabase Cloud with browser sign-in for agents.
- **Studio: Flowrun is written FLOWRUN**, and its icon in the sidebar is a solid one.
- **Fixed: a route of your own was counted as the data API's.** Requests under `/rest` that a flow answers now count as FLOWRUN's in Traffic and Analytics. Older ones stay where they were.
- **Postgres settings**: with separate containers, `jit` is off, as it already was in the all-in-one image. Both use a page cost that fits an SSD and write checkpoints every 15 minutes instead of 5. Log lines no longer wait for the disk, so a crash of the database can lose the last moment of them; project data waits as before. PgBouncer keeps one idle connection for each service instead of five. The Postgres and PgBouncer settings apply when their containers are created again.
- `GET /rest/v1/manage/database/engine` says which database a project is on and what that leaves out.
- `python -m tablo.database.copy_cli --from sqlite:///…` copies a project's rows from SQLite into Postgres.
- **Less work for each request**: a service keeps the result of checking a key's or a token's signature for up to a minute (revocations still apply within 2 seconds), prepares its request record once, and sends records to `control` and `logs` in batches. Only database statements that took 50 ms or failed get a log line; the rest are counted, and every request's trace still shows all of them.
- **Less memory**: image, SSO, passkey and SQL libraries load on first use, and services no longer keep their last 5,000 requests in memory.
- **Quieter when idle**: the log service asks the database nothing while its files stand still, and the gateway in the `tiny` profile no longer spends its time freeing memory.
- Redis gets its password from a file, not on its command line.

## Studio 1.1.0 and `pawabase` 1.1.1 (2026-12-24)

- Lists in Studio have search and filters over them, and keep them when the list is empty.
- Empty pages are a short title, a line and one button, in place of the large illustrations and step cards.
- Tables are more compact, with a count at the bottom, shorter dates and less colour.
- The Pawabase mark at the top left goes to Studio's home, or to your organization's projects on Cloud.
- When a project refuses Studio's session, Studio says why instead of sending you back to sign in in a loop.
- Attack protection shows when each failed sign-in happened.
- `pawabase` 1.1.1 is the all-in-one image with Studio 1.1.0; its other parts are unchanged.

## 1.1.0: `idhub`, `deploy` and `pawabase` (2026-12-24)

- `deploy` 1.1.0: a server running compose sizes itself, by the same rules as the all-in-one image (`docker/profile.sh`, `docker/vm/sizes.sh`): processes grow with the CPUs, Postgres and every container's ceiling with the memory. Before, every server ran the same fixed sizes. Sized for 2 GB, an idle instance uses about 810 MB. A value in `.env` still wins.
- A project can start closed to sign-ups with `SIGNUP_ENABLED=false` (`idhub` 1.1.0); after that it is a setting in Studio. The all-in-one image also reads `LOGS_DAYS` and `RATE_PER_MINUTE`.
- `pawabase/pawabase`: the whole instance in one container (Postgres, Redis, the eight services, the gateway and Studio), built from the published part images and released on its own (`pawabase-vX.Y.Z`). For trying Pawabase and development; first release 1.0.0. 1.0.1 prints why a start failed and takes `ADMIN_PASSWORD` for the Studio password.
- All-in-one 1.1.0: sizes itself to the container's CPU and memory when it starts, from half a CPU and 1 GB (`tiny`) up to a large server, where processes grow with the CPUs and the Postgres cache with the memory. `PAWABASE_OFF` leaves out Studio, realtime or logs.

## Parts: 1.0.0 (2026-12-23)

Every part of an instance is now released on its own, with its own version: `idhub`, `tablo`, `storage_api`, `realtime`, `flowrun`, `control`, `logs`, `gateway`, `studio`, and `deploy` (the compose files and server scripts). A release is a tag `<part>-v<version>`; the first of each is **1.0.0**.

- Each part has a `release.json` (`version`, `min_from`, `requires`, `security`, `schema`) that says what it can be updated from, which other parts it needs, whether it is a security fix, and whether it changes the database in a way the previous version cannot run on.
- Images are public on Docker Hub (`pawabase/<part>`), built for amd64 and arm64 by GitHub Actions when a tag is pushed. Pre-releases never take `latest`. Each image page has a description.
- Compose reads each service's version from `<SERVICE>_VERSION` (`versions.env` on a Cloud server), so one service can move without the rest.
- Rolling updates (`docker/vm/rollout.sh`): a second copy of a service starts, must be healthy, and only then does the old one stop; a failed update is put back. The gateway retries a request for a few seconds while a service is replaced. `docker/vm/deploy.sh` installs a newer `deploy` release.
- Cloud servers publish only the gateway; every other service port stays inside the instance.
- Studio has a Cloud mode: one Studio, built as a static app and served by Cloud under `/<org>/<project>`. Settings → Updates (Cloud only) shows the installed versions and the automatic-update policy.

## Before 1.0.0

- Docker Hub pages for every image (`docker/hub/`), kept in step by a workflow.
- Settings no longer lists Compute in Studio for now.

- Studio rebuilt on TanStack Start, with a feature-based layout.
- PgBouncer in front of Postgres; the logs service reads its log and samples Postgres, shown in Analytics.
- Files default to a local volume; S3 is opt-in.
- Settings sit in Studio's sidebar; pages that need Pawabase Cloud say so instead of failing when self-hosted.
- `services/` is now `apps/`; `deploy/` was split into `docker/` and `bin/`.
- `bin/pawabase`: one command for setup, up, down, logs, psql, backup, restore, keys, doctor and update.
- `docker/compose/` variants: dev, prod, scale, s3, public, backup, monitoring, ci.
