//! The addresses this project tells about its events. Studio knows them by name; the server by id.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;

/// One address with what was sent to it in the last day. Times that count down are seconds, as the pages want them.
const OUT: &str = "jsonb_build_object('name', e.name, 'url', e.url, 'events', \
             e.events, 'enabled', e.enabled, 'created_at', e.created_at, 'old_until', CASE \
             WHEN e.old_until > now() THEN extract(epoch FROM e.old_until)::float8 END,
    'failing_since', extract(epoch FROM e.failing_since)::float8, 'off_reason', \
             e.off_reason, 'headers', e.header_names, 'sent', d.n, 'failed', d.bad, \
             'retrying', d.again, 'last_at', d.last)";
/// Its messages of the last day, counted by how they went.
const DAY: &str = "LEFT JOIN LATERAL (SELECT count(*) n, count(*) FILTER \
             (WHERE j.state = 'failed') bad, count(*) FILTER (WHERE j.state = 'waiting' AND \
             j.attempts > 0) again, max(j.created_at) last FROM pb.jobs j WHERE j.kind = \
             'webhook' AND j.target = e.id AND j.created_at >= now() - interval '24 hours') d \
             ON true";

/// Every address, by name.
pub async fn list(studio: &Studio) -> Result<Answer> {
    Ok(json!({
        "data": studio
            .rows(
                &format!("SELECT {OUT} FROM fn.endpoints e {DAY} ORDER BY e.name"),
                &[],
            )
            .await?
    })
    .into())
}

/// Makes one. Its secret is in this answer and in no later one.
pub async fn create(studio: &Studio, body: Value) -> Result<Answer> {
    let made = studio
        .ask("POST", "/webhooks/v1/manage/outgoing", Some(body))
        .await?;
    Ok(Answer::With(
        http::StatusCode::CREATED,
        json!({"name": made["name"], "secret": made["secret"]}),
    ))
}

/// Changes one: where it sends, about what, with which headers, or whether at all.
pub async fn change(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    studio
        .ask(
            "PATCH",
            &format!("/webhooks/v1/manage/outgoing/{}", id(studio, name).await?),
            Some(body),
        )
        .await?;
    Ok(out(studio, name).await?.into())
}

/// Deletes one. Messages that still waited for it are cancelled by the part that owns them.
pub async fn remove(studio: &Studio, name: &str) -> Result<Answer> {
    studio
        .ask(
            "DELETE",
            &format!("/webhooks/v1/manage/outgoing/{}", id(studio, name).await?),
            None,
        )
        .await?;
    done()
}

/// Makes a new secret. The old one signs as well until `old_until`, so the receiver has time to change over.
pub async fn new_secret(studio: &Studio, name: &str) -> Result<Answer> {
    let made = studio
        .ask(
            "POST",
            &format!(
                "/webhooks/v1/manage/outgoing/{}/rotate",
                id(studio, name).await?
            ),
            None,
        )
        .await?;
    let until = made["old_until"]
        .as_str()
        .and_then(|t| t.parse::<chrono::DateTime<chrono::Utc>>().ok())
        .map(|t| t.timestamp());
    Ok(json!({"secret": made["secret"], "old_until": until}).into())
}

/// Sends a test message.
pub async fn test(studio: &Studio, name: &str) -> Result<Answer> {
    Ok(studio
        .ask(
            "POST",
            &format!(
                "/webhooks/v1/manage/outgoing/{}/test",
                id(studio, name).await?
            ),
            None,
        )
        .await?
        .into())
}

/// The id of the address with this name. An id is taken too: links the pages made earlier have those.
async fn id(studio: &Studio, name: &str) -> Result<String> {
    Ok(studio
        .db()
        .await?
        .query_opt(
            "SELECT id FROM fn.endpoints WHERE name = $1 OR id = $1",
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such webhook."))?
        .get(0))
}
/// One address, by its name.
pub async fn out(studio: &Studio, name: &str) -> Result<Value> {
    studio
        .row(
            &format!("SELECT {OUT} FROM fn.endpoints e {DAY} WHERE e.name = $1"),
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such webhook."))
}
