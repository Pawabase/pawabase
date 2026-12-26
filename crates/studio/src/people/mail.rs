//! The mail that signing in sends: its words, whether it can be sent, and what became of each.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, nothing};
use crate::client::Studio;
use crate::request::{Asked, number, text};

/// What the pages call each mail, and what the server does.
pub const MAILS: [(&str, &str, &str); 9] = [
    ("verify", "verify", "link"),
    ("magic_link", "magic", "link"),
    ("email_code", "email_code", "code"),
    ("recover", "recovery", "link"),
    ("mfa_code", "mfa_code", "code"),
    ("email_change", "email_change", "link"),
    ("invite", "invitation", "link"),
    ("exists", "account_exists", ""),
    ("test", "test", ""),
];

/// `/studio/api/auth/mail…`. The mail account is set where the server runs, so changing it here is refused with where to do it.
pub async fn mail(
    studio: &Studio,
    method: &str,
    rest: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    Ok(match (method, rest) {
        ("GET", []) => account(studio),
        ("PUT" | "DELETE", []) => {
            return Err(Error::conflict(
                "Mail is sent through the server's own mail account. Set \
             SMTP_URL and MAIL_FROM where the server runs, and start it again.",
            )
            .code("set_on_server"));
        }
        ("POST", ["test"]) => {
            studio
                .ask(
                    "POST",
                    "/auth/v1/manage/email/test",
                    Some(json!({"to": body["to"]})),
                )
                .await?
        }
        ("GET", ["messages"]) => messages(studio).await?,
        ("GET", ["log"]) => log(studio, query).await?,
        _ => return Err(nothing()),
    }
    .into())
}

/// Which account mail goes through.
fn account(studio: &Studio) -> Value {
    let on = studio.app.settings.smtp_url.is_some();
    json!({
        "own": null,
        "via": if on { "project" } else { "none" },
        "from": studio.app.settings.mail_from
    })
}

/// The words each mail starts with, as the server has them. The pages write a place for a value with one brace, the server with two.
pub async fn messages(studio: &Studio) -> Result<Value> {
    let all = studio.get("/auth/v1/manage/templates").await?;
    Ok(json!({
        "data": all["data"].as_array().map(|a| a.iter().filter_map(|t| {
                    let (kind, _, needs) = MAILS.iter().find(|(_, ours, _)| *ours == text(t, "name"))?;
                    let standard = if t["default"].is_object() { &t["default"] } else { t };
                    let word = |name: &str| text(standard, name).replace("{{", "{").replace("}}", "}");
                    Some(json!({"kind": kind, "subject": word("subject"), "text": word("text"), "needs": needs}))
                }).collect::<Vec<_>>())
    }))
}

/// The latest mails, and whether each was sent.
pub async fn log(studio: &Studio, query: &Asked) -> Result<Value> {
    Ok(json!({
        "data": studio.rows("SELECT jsonb_build_object('id', id, 'to', target, 'kind', \
                 CASE payload->>'what' WHEN 'magic' THEN 'magic_link' WHEN 'recovery' THEN \
                 'recover' WHEN 'invitation' THEN 'invite' WHEN 'signup' THEN 'verify' ELSE \
             payload->>'what' END, 'subject', coalesce(payload->>'subject', ''),
            'status', CASE WHEN state = 'waiting' THEN 'queued' WHEN state = 'running' \
                 THEN 'sending' WHEN state = 'done' AND coalesce((result->>'sent')::bool, false) \
                 THEN 'sent' ELSE 'failed' END, 'error', CASE WHEN state = 'done' AND NOT \
                 coalesce((result->>'sent')::bool, false) THEN 'Not sent: there was nobody to \
             write to, or the server has no mail account.' ELSE error END,
            'sent_at', finished_at, 'created_at', created_at) FROM pb.jobs WHERE kind = \
                 'auth_mail' ORDER BY id DESC LIMIT $1", &[&number(query, "limit", 100, 1, 500)]).await?
    }))
}
