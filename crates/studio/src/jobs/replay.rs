//! Changing the queue: running something again, sooner, or not at all.
//!
//! A run in the history is never changed. Running it again makes a new job that points back at the first, so both can be read later.

use deadpool_postgres::GenericClient;
use kernel::jobs::{Jobs, NewJob};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;

/// Runs again the jobs that were chosen, or every one that failed lately and was not run again yet. All of them are queued, or none.
pub async fn replay_many(studio: &Studio, kind: &'static str, body: Value) -> Result<Answer> {
    let word = |name: &str| body[name].as_str().filter(|v| !v.is_empty());
    let ids: Option<Vec<String>> = body["ids"].as_array().map(|all| {
        all.iter()
            .filter_map(|v| v.as_str().map(str::to_owned))
            .take(1000)
            .collect()
    });
    if ids.is_none() && body["failed"] != true {
        return Err(Error::invalid("Say which runs, or all that failed."));
    }
    let hours = body["hours"].as_i64().unwrap_or(24).clamp(1, 24 * 30) as i32;
    let mut client = studio.db().await?;
    let tx = client.transaction().await?;
    let found = tx
        .query(
            "SELECT j.id FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id \
             = j.target WHERE j.kind = $1 AND j.state NOT IN ('waiting', 'running') AND CASE \
             WHEN $2::text[] IS NULL THEN j.state = 'failed' AND j.created_at >= now() - \
             make_interval(hours => $3)
                AND NOT EXISTS (SELECT 1 FROM pb.jobs a WHERE a.again_of = j.id) ELSE \
             j.id = ANY($2) END AND ($4::text IS NULL OR j.target = $4 OR e.name = $4) AND \
             ($5::text IS NULL OR j.payload->>'schedule' = $5) AND ($6::text IS NULL OR \
             j.started_by = 'webhook:' || $6) ORDER BY j.id LIMIT 1000",
            &[
                &kind,
                &ids,
                &hours,
                &word("target").or(word("webhook")),
                &word("trigger"),
                &word("source"),
            ],
        )
        .await?;
    for row in &found {
        again(&tx, kind, row.get(0), None).await?;
    }
    tx.commit().await?;
    studio.app.jobs.wake();
    studio
        .audit(
            if kind == "webhook" {
                "deliveries.replayed"
            } else {
                "runs.replayed"
            },
            "",
            json!({"count": found.len()}),
        )
        .await?;
    Ok(json!({"count": found.len()}).into())
}

/// Runs one job again, with the data it had or with other data.
pub async fn replay_one(
    studio: &Studio,
    kind: &'static str,
    id: &str,
    body: Value,
) -> Result<Answer> {
    let made = again(&studio.db().await?, kind, id, body.get("data")).await?;
    studio.app.jobs.wake();
    studio
        .audit(
            if kind == "webhook" {
                "delivery.replayed"
            } else {
                "run.replayed"
            },
            id,
            json!({"as": made}),
        )
        .await?;
    Ok(json!({"id": made}).into())
}

/// Lets a job that waits for its time run at once.
pub async fn now(studio: &Studio, kind: &str, id: &str) -> Result<Answer> {
    if studio
        .db()
        .await?
        .execute(
            "UPDATE pb.jobs SET due_at = now() WHERE id = $1 AND kind = \
             $2 AND state = 'waiting'",
            &[&id, &kind],
        )
        .await?
        == 0
    {
        return Err(Error::conflict("It is not waiting any more."));
    }
    studio.app.jobs.wake();
    done()
}

/// Takes a job out of the queue. One that runs already is told to stop, on whichever server it is.
pub async fn stop(studio: &Studio, kind: &str, id: &str) -> Result<Answer> {
    if studio
        .db()
        .await?
        .execute(
            "UPDATE pb.jobs SET state = 'cancelled', finished_at = \
             now(), locked_until = NULL WHERE id = $1 AND kind = $2 AND state IN ('waiting', \
             'running')",
            &[&id, &kind],
        )
        .await?
        == 0
    {
        return Err(Error::conflict("It is not waiting any more."));
    }
    studio.app.tell(&format!("functions:stop:{id}")).await?;
    done()
}

/// Queues a run once more: as it was, or with other data. What happened stays as it was.
pub async fn again(
    client: &impl GenericClient,
    kind: &'static str,
    id: &str,
    data: Option<&Value>,
) -> Result<Option<String>> {
    let row = client
        .query_opt(
            "SELECT target, payload, event_id, max_attempts, state IN \
             ('waiting', 'running'), started_by FROM pb.jobs WHERE id = $1 AND kind = $2",
            &[&id, &kind],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such run. Only the latest are kept."))?;
    if row.get(4) {
        return Err(Error::conflict("It is still waiting or running.").code("not_finished"));
    }
    let mut payload: Value = row.get(1);
    if let Some(data) = data {
        // as it was it keeps its message id, so whoever got it can tell; with other data it is a new message
        if kind == "webhook" {
            payload["id"] = kernel::id().into();
            payload["data"] = data.clone();
        } else if payload["event"].is_object() {
            payload["event"]["id"] = kernel::id().into();
            payload["event"]["data"] = data.clone();
        } else if payload["request"].is_object() {
            payload["request"] = data.clone();
        } else {
            payload["data"] = data.clone();
        }
    }
    let job = NewJob {
        started_by: row.get(5),
        event_id: row.get(2),
        max_attempts: row.get(3),
        ..NewJob::new(kind, row.get::<_, String>(0), payload)
    };
    let made = Jobs::enqueue(client, &job).await?;
    client
        .execute(
            "UPDATE pb.jobs SET again_of = $2, by_hand = true WHERE id = $1",
            &[&made, &id],
        )
        .await?;
    Ok(made)
}
