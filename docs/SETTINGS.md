# Settings

They go in `.env`. `self-hosted/pawabase.sh setup` writes one with everything that is needed.

## On a server

On a server, set `PUBLIC_URL`, and either put it behind your own proxy (`TRUSTED_PROXIES=1`), or let it serve HTTPS itself: `TLS_LISTEN=0.0.0.0:8443` with `TLS_DOMAINS=api.example.com`
(a certificate is fetched and renewed; port 443 must reach it), or with `TLS_CERT` and `TLS_KEY`.

## Every setting

| Name | What | Unless set |
| --- | --- | --- |
| `DATABASE_URL` | Postgres 16 or later; the role must own the database | needed |
| `PAWABASE_SECRET` | 32 or more characters; seals everything secret in the database. Losing it loses them | needed |
| `PUBLIC_URL` | where people reach it | `http://localhost:8000` |
| `PUBLISHABLE_KEY`, `SECRET_KEY` | the first API keys | made at the first start |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the first person in Studio | a code in the log |
| `CLOUD_KEYS` | set by Pawabase Cloud, as `name:public key`. Whoever Cloud signs in may open Studio | nobody |
| `ALLOWED_ORIGINS` | websites that may call it from a browser | any |
| `TRUSTED_PROXIES` | how many proxies are in front | 0 |
| `RATE_PER_MINUTE` | requests one address may make | no limit |
| `MAX_BODY_MB`, `STATEMENT_TIMEOUT_MS`, `DATABASE_CONNECTIONS` | limits | 10, 15000, 4 for each CPU |
| `FUNCTIONS`, `FUNCTIONS_MEMORY_MB`, `FUNCTIONS_TIMEOUT`, `FUNCTIONS_AT_ONCE`, `FUNCTIONS_PRIVATE_NETWORK` | functions | on, 64, 30 s, 8 for each CPU, off |
| `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_PREFIX` | where files are kept | the `DATA` folder |
| `SMTP_URL`, `MAIL_FROM` | sending sign-in email | none is sent |
| `LEAKED_PASSWORDS_URL` | who is asked whether a new password has leaked; it only hears the start of a hash | Have I Been Pwned |
| `CAPTCHA_VERIFY_URL` | who checks the answers of an outside captcha | the provider's own address |
| `DNS_SERVERS` | who is asked for the records that prove an email domain, as `1.1.1.1, 8.8.8.8` | those of the computer |
| `LOG`, `LOG_FORMAT=json` | what is logged | `info` |
