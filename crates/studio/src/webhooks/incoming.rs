//! The addresses other services send to, how each of them signs, and which function gets what they send.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;
use crate::request::{encode, text};

/// One address, with what came to it in the last day. `$1` is where such addresses start.
const IN: &str = "jsonb_build_object('name', s.name, 'kind', s.kind, \
             'options', jsonb_build_object('header', '', 'algorithm', 'sha256', 'encoding', \
             'hex', 'prefix', '', 'id_header', '') || s.options, 'function', s.function, \
             'enabled', s.enabled, 'created_at', s.created_at,
    'received', r.n, 'refused', r.bad, 'last_at', r.last, 'has_secret', s.sealed IS NOT \
             NULL, 'url', $1::text || s.name)";
/// Its messages of the last day, and how many of them were refused.
const DAY_IN: &str = "LEFT JOIN LATERAL (SELECT count(*) n, count(*) FILTER \
             (WHERE r.refused IS NOT NULL) bad, max(r.at) last FROM fn.received r WHERE \
             r.source = s.name AND r.at >= now() - interval '24 hours') r ON true";

/// Every address, by name.
pub async fn list(studio: &Studio) -> Result<Answer> {
    Ok(json!({
        "data": studio
            .rows(
                &format!("SELECT {IN} FROM fn.sources s {DAY_IN} ORDER BY s.name"),
                &[&address(studio)],
            )
            .await?
    })
    .into())
}

/// Makes one.
pub async fn create(studio: &Studio, body: Value) -> Result<Answer> {
    studio
        .ask(
            "POST",
            "/webhooks/v1/manage/incoming",
            Some(tidy(body.clone())),
        )
        .await?;
    Ok(Answer::With(
        http::StatusCode::CREATED,
        incoming(studio, text(&body, "name")).await?,
    ))
}

/// Changes one.
pub async fn change(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    studio
        .ask(
            "PATCH",
            &format!("/webhooks/v1/manage/incoming/{}", encode(name)),
            Some(tidy(body)),
        )
        .await?;
    Ok(incoming(studio, name).await?.into())
}

/// Deletes one, with the messages that came to it.
pub async fn remove(studio: &Studio, name: &str) -> Result<Answer> {
    studio
        .ask(
            "DELETE",
            &format!("/webhooks/v1/manage/incoming/{}", encode(name)),
            None,
        )
        .await?;
    done()
}

/// One address, by its name.
pub async fn incoming(studio: &Studio, name: &str) -> Result<Value> {
    studio
        .row(
            &format!("SELECT {IN} FROM fn.sources s {DAY_IN} WHERE s.name = $2"),
            &[&address(studio), &name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such webhook."))
}

/// Where the addresses others send to start.
fn address(studio: &Studio) -> String {
    format!("{}/webhooks/v1/", studio.url())
}
/// An empty secret means it is left as it is.
fn tidy(mut body: Value) -> Value {
    if let Some(b) = body.as_object_mut()
        && b.get("secret").is_some_and(|v| v.as_str() == Some(""))
    {
        b.remove("secret");
    }
    body
}
