# Self-hosted Pawabase

Pawabase and Postgres on one server, with backups, HTTPS and upgrades.

You need a Linux server or a Mac with Docker and Docker Compose 2.20 or later, and `curl`. Deploying functions from
a file also needs `jq` or `python3`.

## Try it on your computer

```bash
./pawabase.sh setup
./pawabase.sh up
```

Open <http://localhost:8000> and sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from the `.env` file in this folder.

## Put it on a server

Point your domain at the server and open ports 80 and 443. Then:

```bash
ADMIN_EMAIL=you@example.com ./pawabase.sh setup api.example.com
./pawabase.sh up
```

The certificate is fetched and renewed for you. Without a domain, Pawabase listens only on the server itself
(`127.0.0.1`), so put your own proxy in front of it and set `TRUSTED_PROXIES=1`.

Keep a copy of `.env` somewhere safe. `PAWABASE_SECRET` in it unlocks everything secret in the database, and a backup
cannot be restored without it.

## Coming from the old `setup.sh`

Your data is in the Compose project `pawabase-core`. Keep it: copy the old `.env` into this folder, add these two
lines to it, and run `./pawabase.sh up`.

```bash
NAME=pawabase-core
PAWABASE_VERSION=2.9.0
```

## Deploy a function

```bash
./pawabase.sh deploy hello.ts             # makes "hello", or updates it
./pawabase.sh deploy code.ts order-total  # another name
```

From your own computer to your server, give it the address and the secret key:

```bash
export PAWABASE_URL=https://api.example.com
export PAWABASE_SECRET_KEY=pb_sk_…
./pawabase.sh deploy hello.ts
```

## Backups

A backup is taken every day into `backups/`, and kept for 7 days. It holds the database and the uploaded files.

```bash
./pawabase.sh backup                    # one now
./pawabase.sh backups                   # list them
./pawabase.sh restore 20261228-174140   # replaces what is there
```

The backups are on the same server as your data. Copy `backups/` to another machine too, for example with a daily
`rsync`, or a lost disk takes both.

To move to a new server: copy this folder with its `.env` and `backups/`, run `./pawabase.sh up`, then `restore`.

If files are kept in a bucket (`S3_BUCKET`), the backups do not hold them. Turn on versioning for the bucket.

## Upgrade

```bash
./pawabase.sh upgrade 2.9.0
```

It takes a backup, then moves to that version. If the new version does not start, it tells you how to go back.

## Settings

Change `.env`, then run `./pawabase.sh up`. Every setting Pawabase reads is listed in
[docs/SETTINGS.md](../docs/SETTINGS.md). These belong to this folder:

| Name | What | Unless changed |
| --- | --- | --- |
| `PAWABASE_VERSION` | the image that runs | set by `setup` |
| `NAME` | the Compose project name | `pawabase` |
| `BIND`, `PORT` | where it listens on the server | `127.0.0.1`, `8000` |
| `DOMAIN`, `COMPOSE_PROFILES=https` | HTTPS for that domain | off |
| `BACKUP_EVERY_HOURS`, `BACKUP_KEEP_DAYS` | how often, and for how long | `24`, `7` |
| `PG_SHARED_BUFFERS`, `PG_CACHE`, `PG_MAX_CONNECTIONS` | Postgres memory and connections | `128MB`, `768MB`, `60` |

## Other commands

`./pawabase.sh status`, `logs`, `down`. Stopping keeps your data; it lives in Docker volumes.
