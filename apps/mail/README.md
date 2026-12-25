# Mail

Mail sends a project's email: from your apps, from flows, and from Studio. It keeps the templates, retries what fails, and shows what became of every message.

Port **33917**.

It is optional. No other service needs it to start or to work: without it, control answers its questions about mail with "none", a flow step that sends an email fails and says why, and Studio hides the Mail pages. Sign-in email is idhub's own and never goes through here.

## What it does

- Send: `POST /mail/v1/send` with a secret key; now or at a time you choose
- Templates with drafts, versions, a preview and a shared brand kit
- One provider for the project, saved sealed: your own SMTP server or a Sendly account
- A queue with retries, so a slow mail server never holds a request
- Delivery events from Sendly at `/mail/v1/hooks/sendly` and `/mail/v1/hooks/sendly/own`
- Insights: delivered, opened, bounced, and why

Studio manages these under `/mail/v1/manage` (`mail/…`, `mail-templates`). `secrets`, `domains` and `integrations` under that prefix are control's; the gateway sends them there.

## What it asks of others

- idhub, for the plan's limits. No answer means no limit.
- control, for a secret, only when the provider names one (`secret://NAME`). No answer means the message waits and is tried again.
- flowrun, for the flows that send a template. No answer means none are listed.

## Settings

`MAIL_*`, listed in `mail/settings.py`. `MAIL_SMTP_HOST` or `MAIL_SENDLY_KEY` is what mail goes out with until a provider is saved in Studio.

## Run

```bash
uv run uvicorn mail.app:app --port 33917
```

## Test

```bash
uv run pytest
```
