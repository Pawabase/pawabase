//! The project's events: what happened, and what each of them started.

use kernel::events::Events;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::Answer;
use crate::client::Studio;
use crate::request::{Asked, asked, number, text};

/// An event. Where it is from is told by the start of its name.
const EVENT: &str = "jsonb_build_object('n', e.seq, 'id', e.id, 'type', e.type, \
             'source', CASE WHEN e.type LIKE 'files.%' THEN 'files' WHEN e.type LIKE 'user.%' \
             OR e.type LIKE 'org.%' THEN 'auth' ELSE 'data' END, 'actor', e.actor,
    'subject', coalesce(e.data->'record'->>'id', e.data->>'id', e.data->>'name'), 'at', \
             e.created_at, 'data', e.data, 'started', (SELECT count(*) FROM pb.jobs j WHERE \
             j.event_id = e.id), 'note', NULL)";

/// The latest events. `before` is the number of the last one a page has, to ask for older ones.
pub async fn list(studio: &Studio, query: &Asked) -> Result<Answer> {
    let started = asked(query, "started").map(|v| v == "yes");
    Ok(json!({
    "data": studio.rows(&format!("SELECT {EVENT} FROM pb.events e WHERE ($1::text IS NULL OR \
             e.type = $1) AND ($2::bool IS NULL OR EXISTS (SELECT 1 FROM pb.jobs j WHERE \
             j.event_id = e.id) = $2) AND ($3::bigint IS NULL OR e.seq < $3) ORDER BY e.seq \
             DESC LIMIT $4"),
                &[&asked(query, "type"), &started, &asked(query, "before").and_then(|v| v.parse::<i64>().ok()), &number(query, "limit", 100, 1, 1000)]).await?
}).into())
}

/// Sends an event by hand. Whatever listens to it cannot tell it from one that happened.
pub async fn send(studio: &Studio, body: Value) -> Result<Answer> {
    let kind = text(&body, "type").trim();
    if kind.is_empty()
        || kind.len() > 200
        || !kind.contains('.')
        || !kind
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    {
        return Err(Error::invalid(
            "An event's name is words with dots between, such as order.paid.",
        ));
    }
    let data = body
        .get("data")
        .filter(|d| !d.is_null())
        .cloned()
        .unwrap_or_else(|| json!({}));
    let id = Events::emit(&studio.db().await?, kind, &data, studio.ctx.actor(), 0).await?;
    studio.app.events.wake();
    Ok(Answer::With(
        http::StatusCode::CREATED,
        json!({"id": id, "type": kind}),
    ))
}

/// One event, with the runs and messages it started.
pub async fn one(studio: &Studio, id: &str) -> Result<Answer> {
    let mut found = studio
        .row(
            &format!("SELECT {EVENT} FROM pb.events e WHERE e.id = $1 OR e.seq::text = $1"),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such event. Only the latest are kept."))?;
    found["work"] = studio
        .rows(
            "SELECT jsonb_build_object('id', j.id, 'kind', j.kind, \
             'target', coalesce(e.name, j.target), 'state', CASE j.state WHEN 'cancelled' THEN \
             'stopped' ELSE j.state END, 'error', j.error, 'attempts', j.attempts) FROM \
             pb.jobs j LEFT JOIN fn.endpoints e ON j.kind = 'webhook' AND e.id = j.target \
             WHERE j.event_id = $1 ORDER BY j.id LIMIT 200",
            &[&text(&found, "id")],
        )
        .await?
        .into();
    Ok(found.into())
}
