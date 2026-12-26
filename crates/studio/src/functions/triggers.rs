//! What starts functions: events they hear, and times they run at.

use chrono::{DateTime, Utc};
use kernel::jobs::{Jobs, NewJob};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done, nothing};
use crate::client::Studio;
use crate::functions::definitions::at;
use crate::request::{Asked, asked, encode, text};

/// A trigger, with its times as seconds.
const TRIGGER: &str = "jsonb_build_object('id', t.id, 'function', t.function, \
             'kind', t.kind, 'event', t.event, 'cron', t.cron, 'every', t.every, 'timezone', \
             t.timezone, 'data', coalesce(t.data, '{}'), 'enabled', t.enabled,
    'next_at', CASE WHEN t.enabled THEN extract(epoch FROM t.next_at)::float8 END, \
             'last_at', extract(epoch FROM t.last_at)::float8, 'created_at', t.created_at)";

/// Every trigger, or those of one function.
pub async fn list(studio: &Studio, query: &Asked) -> Result<Answer> {
    Ok(json!({
        "data": studio
            .rows(
                &format!(
                    "SELECT {TRIGGER} FROM fn.triggers t WHERE $1::text IS NULL \
                 OR t.function = $1 ORDER BY t.id"
                ),
                &[&asked(query, "function")],
            )
            .await?
    })
    .into())
}

/// Gives a function another trigger.
pub async fn create(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    let made = studio
        .ask("POST", &at(name, "/triggers"), Some(body))
        .await?;
    Ok(Answer::With(
        http::StatusCode::CREATED,
        trigger(studio, text(&made, "id")).await?,
    ))
}

/// Reads, changes or deletes one. Its page knows only the trigger's id; the server wants its function's name too, so that is looked up first.
pub async fn one(studio: &Studio, method: &str, id: &str, body: Value) -> Result<Answer> {
    let found = trigger(studio, id).await?;
    let path = at(
        text(&found, "function"),
        &format!("/triggers/{}", encode(id)),
    );
    match method {
        "GET" => Ok(found.into()),
        "PATCH" => {
            studio.ask("PATCH", &path, Some(body)).await?;
            Ok(trigger(studio, id).await?.into())
        }
        "DELETE" => {
            studio.ask("DELETE", &path, None).await?;
            done()
        }
        _ => Err(nothing()),
    }
}

/// Runs a schedule now, beside its own times. The run is marked as made by hand.
pub async fn run(studio: &Studio, id: &str, body: Value) -> Result<Answer> {
    let found = trigger(studio, id).await?;
    if found["kind"] != "schedule" {
        return Err(Error::conflict(
            "Only a schedule can be run by hand. Send its event instead.",
        ));
    }
    let data = body
        .get("data")
        .cloned()
        .unwrap_or_else(|| found["data"].clone());
    let client = studio.db().await?;
    let job = Jobs::enqueue(
        &client,
        &NewJob {
            started_by: "schedule".into(),
            ..NewJob::new(
                "function",
                text(&found, "function"),
                json!({"data": data, "schedule": id}),
            )
        },
    )
    .await?;
    client
        .execute("UPDATE pb.jobs SET by_hand = true WHERE id = $1", &[&job])
        .await?;
    studio.app.jobs.wake();
    studio
        .audit("trigger.run", text(&found, "function"), json!({"id": id}))
        .await?;
    Ok(json!({"id": job}).into())
}

/// One trigger, with the next five times it runs when it is a schedule.
///
/// The times are worked out with the same code that plans them, so the page cannot promise a time the server does not keep.
async fn trigger(studio: &Studio, id: &str) -> Result<Value> {
    let mut found = studio
        .row(
            &format!("SELECT {TRIGGER} FROM fn.triggers t WHERE t.id = $1"),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such trigger."))?;
    let mut upcoming = Vec::new();
    if found["kind"] == "schedule"
        && let Some(at) = found["next_at"].as_f64()
    {
        let mut next: Option<DateTime<Utc>> = DateTime::from_timestamp(at as i64, 0);
        while let Some(time) = next
            && upcoming.len() < 5
        {
            upcoming.push(time.timestamp());
            next = ::functions::next_time(
                found["cron"].as_str(),
                found["every"].as_i64().map(|n| n as i32),
                text(&found, "timezone"),
                Some(time),
                time,
            )
            .ok();
        }
    }
    found["upcoming"] = json!(upcoming);
    Ok(found)
}
