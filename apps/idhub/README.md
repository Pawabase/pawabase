# Idhub

Idhub is the identity service of a Pawabase instance. It signs people in, keeps their sessions, issues API keys, stores named policies, and holds the list of environments.

Port **38471**.

## What it does

- Sign-up, sign-in, guests, password reset, email verification, magic links and emailed codes
- Sending those emails itself (SMTP or Sendly), with a queue, a log and limits (`idhub/identity/emails`)
- Sessions: refresh, sign out, list devices, sign-in history
- Second factors: authenticator apps, emailed codes, recovery codes, passkeys
- Social sign-in (Google, GitHub, Discord, Microsoft, Apple) and company login (OIDC or SAML)
- The signed-in person's profile and picture
- Organizations, members, roles, invitations
- Named policies that other parts of the instance use to decide who may read or write
- API keys: publishable, secret, personal and machine keys, with scopes, rotation and revoke
- Environments: create, rename, settings, auth configuration
- Admin tools for people in an environment: list, invite, disable, roles

Apps talk to `/auth/v1` and `/access/v1`. Studio and operators use `/admin/v1` and `/platform/v1`.

## Run

```bash
uv run uvicorn idhub.app:app --port 38471
```

## Test

```bash
uv run pytest
```
