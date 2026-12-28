# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Email **teams@pawabase.com** with what you found, how to reproduce it and
which version or commit it affects. We will reply within a few days, tell you whether we can reproduce it, and credit you when it is
fixed unless you would rather stay anonymous.

## What counts

Anything that lets someone read or change data they should not, act as another user, get past the check of API keys, or run code on an
instance. A leaked default, a missing check or a weak token are all in scope.

## Running an instance safely

- Keep `.env` private: it holds the secret that seals the database, and the keys. `self-hosted/pawabase.sh setup` makes fresh ones; never use the same ones for two instances.
- Postgres has no open port in `self-hosted/compose.yml`. Keep it that way.
- Serve HTTPS: with a proxy in front, or with `TLS_LISTEN`. The README says how.
- Update regularly.
