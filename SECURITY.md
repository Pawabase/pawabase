# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Email **teams@pawabase.com** with what you found, how to reproduce it and
which version or commit it affects. We will reply within a few days, tell you whether we can reproduce it, and credit you when it is
fixed unless you would rather stay anonymous.

## What counts

Anything that lets someone read or change data they should not, act as another user, get past the gateway's key check, or run code on an
instance. A leaked default, a missing check or a weak token are all in scope.

## Running an instance safely

- Keep `.env` private: it holds the signing seed and every password. `bin/setup.py` makes fresh ones; never reuse them across instances.
- Postgres is bound to `127.0.0.1` and never opened to other machines. Keep it that way.
- Put the gateway behind HTTPS (`docker/certs`, or `docker/compose/public.yml`) before exposing it.
- Use `docker/compose/prod.yml` for a real server.
- Update regularly: `bin/pawabase update`.
