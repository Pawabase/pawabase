# Changelog

What changed in each version of Pawabase, in short. With pictures and links: [pawabase.com/changelog](https://pawabase.com/changelog).

## 2.9.1 - 2027-01-01

Studio says when a project's server is billed by the month, as it is in Nigeria on Pawabase Cloud.

### Changed
- Settings → Compute says that pausing does not pause a monthly bill, and what a bigger size costs now.

## 2.9.0 - 2027-01-01

Deploy from GitHub: connect a repository to a project in Pawabase Cloud, and every push brings its functions and its database up to date.

### Added
- **Deployments** in Studio, for projects in Pawabase Cloud. It lists every push with its steps, says what each one changed and why one failed, and can deploy now, approve, cancel, or go back to an earlier one.
- The settings of a connected repository: its branch and folder, and whether to deploy every push, check pull requests, wait for approval, or replace changes made in Studio.

On your own server, deploy with the CLI or over HTTP as before.

## 2.8.0 - 2026-12-31

Tables stay right however they are changed: in Studio, in the SQL editor, with `psql`, or by a migration tool.

### Security
- What you say about a table belongs to that table, not to its name. Before, when a table was dropped or renamed with SQL and another one was made with the old name, the new table took over the old rules, so it could be open to people nobody had let in. Now it starts closed, and a renamed table keeps its rules.
- A rule that needs a column that is gone lets nobody in, whatever the rest of it says. Studio shows which rule it is and what it misses.

### Added
- A table made with SQL is in the API and in Studio by itself. Only secret keys can use it until you answer one question: who can use it?
- Changes made by other programs are seen within a few seconds, on every server, and Studio's pages see them at once.
- When a column is renamed with SQL, everything that names it follows: rules, the owner, search, hidden and read-only fields, its description, and the policies only that table uses.

### Changed
- `GET /rest/v1/{table}` with a secret key now answers for a table made with SQL. It was a 404 until the table was put in the API. To keep one out, send `{"exposed": false}` to `PATCH /rest/v1/manage/tables/{table}`.
- The published API reference leaves out tables nobody has said anything about yet.

## 2.7.0 - 2026-12-31

### Added
- Pawa opens over any page of Studio, from the button at the top or with ⌘I. It slides in from the right without squeezing the page, can be made wider, and keeps its conversation as you move around.
- Pawa knows what is open. Beside a function it reads your code, what you selected, the last try and what stopped a deploy, and puts code in the editor for you to deploy. Beside a policy it writes the rule into the form and shows who gets in.
- Each change waits for your yes with the code or rule it changes side by side with what is there now, and most changes can be undone.
- Ask Pawa why, beside a failed run, a failed try and a refused deploy, and from the search (⌘K).

### Fixed
- A policy that names another inside a rule, such as `{"any": ["owner", {"role": "admin"}]}`, is read right in Studio's preview and its form. The server always did.

## 2.6.5 - 2026-12-31

### Fixed
- Mail through Sendly goes to its new address, `api.sendlyai.app`. The old one no longer exists, so projects that send with Sendly need this version.

### Removed
- What was left of SQLite in Studio. Every project runs on Postgres.

## 2.6.4 - 2026-12-31

Nothing changes in how Pawabase works. A small release to try update notices with.

## 2.6.3 - 2026-12-31

Nothing changes in how Pawabase works. A small release to try update notices with.

## 2.6.2 - 2026-12-31

### Fixed
- Settings → AI builder opens on plans that include the builder; it crashed before.

### Added
- Cloud projects: the notification bell shows new versions, waiting security fixes and updates that did not work.

## 2.6.1 - 2026-12-31

Nothing changes in how Pawabase works. A small release to try updates with.

## 2.6.0 - 2026-12-31

### Added
- Cloud projects: Settings → Updates chooses which versions install by themselves (security fixes, patches, minor versions or everything) and how often, and has a button to move to a newer Postgres.

## 2.5.0

### Fixed
- The status page is served, at `/status-page` under the project's address (and `/status-page.json`). Studio linked to an address that nothing answered.

## 2.4.0 - 2026-12-30

A new guide in Studio, and a program that is easier to build.

### Changed

- The Studio guide is new: a picture for each step, a guide for files and realtime, and steps checked against the pages they open. It no longer says a table has to be applied after saving.
- The program is built as separate crates (`crates/parts`), one for each part, so a change to one part does not compile all of them again. The source files did not move, and nothing changes for those who run Pawabase.

## 2.3.0 - 2026-12-29

Pawabase now comes with Postgres inside, if you want it to.

### Changed

- `pawabase/pawabase` includes Postgres with pgvector. One `docker run` is enough. When `DATABASE_URL` is set it uses that database and starts none of its own, so an existing setup carries on as before.
- `pawabase/core` is new: the program without Postgres. `self-hosted/` uses it.

### Added

- A function can be several files, in Studio and in the API.

## 2.2.0 - 2026-12-29

Sign-in for companies, services and AI agents, tools for personal data, and an import from Supabase.

### Added

**Import**

- Import a Supabase project from Studio: tables, row level security, people with their passwords and authenticator apps, files and sign-in settings. You see the whole plan before anything changes.
- Access rules that cannot be understood are closed, and listed.

**Organizations**

- Enterprise sign-in with OpenID Connect, such as Okta, Microsoft Entra ID and Google Workspace. An organization can make it the only way in, and give roles by group.
- Email domains for organizations, proven with a DNS record. People with an address there can be offered the organization, or join by themselves.

**Services and keys**

- Machine accounts for services and AI agents, with their own access and keys (`pbm_`).
- API keys that belong to a person (`pbu_`).
- Token profiles: short-lived tokens for other services, with the claims you choose. You also choose what sign-in tokens say.

**Security**

- Bot protection, with a widget for any form.
- New passwords can be checked against known leaks. Only the start of a hash is sent.
- Old passwords can be refused, and passwords can expire.
- Remembered devices, and a mail about a sign-in from a new one.
- A second step can be asked of admins only.

**People**

- Export everything kept about one person, or erase it. Each request is kept as a record with no personal data in it.
- Extra questions at sign-up.
- Terms people accept, asked again when their version changes.

**Settings of the server**

- `LEAKED_PASSWORDS_URL`, `CAPTCHA_VERIFY_URL` and `DNS_SERVERS`. All three are optional.

### Changed

- People have a `phone` in what the API answers. It is `null` when there is none.
- `GET /auth/v1/settings` also says the sign-up questions, the terms and the bot protection.
- Organization owners and admins have a new permission, `org:domains.manage`.

### Upgrading

- From 2.0 or 2.1: use the new image. The database is changed at the first start. Back it up first, as before every upgrade.
- There is no upgrade from 1.x.

### Known limits

- Enterprise sign-in does not support SAML.
- The import is new. It has been tested against a stand-in for Supabase, not yet a hosted project, so read the plan and check the result before you switch over.
