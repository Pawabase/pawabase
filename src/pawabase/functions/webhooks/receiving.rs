//! What happens to a message once it is taken: its run, and how long it is kept.

use std::time::{Duration, Instant};

use crate::engine::jobs::{Jobs, NewJob};
use crate::engine::{App, Error, Result};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

use crate::functions::execution::Given;
use crate::functions::queue;
use crate::functions::state::{Functions, lock};
use crate::functions::webhooks::verify::contents;

/// Messages kept for each address, and refused ones.
const KEPT: i64 = 5000;

/// The same for refused ones.
const KEPT_REFUSED: i64 = 200;

/// Queues the function a message is for, and notes the run beside the message.
pub async fn start_function(
    client: &impl deadpool_postgres::GenericClient,
    id: &str,
    source: &str,
    function: &str,
) -> Result<Option<String>> {
    let job = Jobs::enqueue(
        client,
        &NewJob {
            started_by: format!("webhook:{source}"),
            ..NewJob::new(queue::RUN_JOB, function, json!({"received": id}))
        },
    )
    .await?;
    client.execute("UPDATE fn.received SET job = $2 WHERE id = $1", &[&id, &job]).await?;
    Ok(job)
}

/// Written down without what it said, once a second at most for an address.
pub async fn refuse(
    app: &App,
    functions: &Functions,
    name: &str,
    why: &str,
    ip: &str,
) -> Result<()> {
    {
        let mut refused = lock(&functions.refused);
        refused.retain(|_, at| at.elapsed() < Duration::from_secs(1));
        if refused.contains_key(name) {
            return Ok(());
        }
        refused.insert(name.into(), Instant::now());
    }
    app.db()
        .await?
        .execute(
            "INSERT INTO fn.received (id, source, ip, refused) VALUES ($1, $2, $3, $4)",
            &[&crate::engine::id(), &name, &ip, &why],
        )
        .await?;
    Ok(())
}

/// What the function is given: the request as its sender made it, and the same thing read, as an event.
pub async fn given(app: &App, id: &str, mut trigger: Value) -> Result<Given> {
    let row = app
        .db()
        .await?
        .query_opt(
            "SELECT source, key, type, headers, body, at FROM fn.received WHERE id = $1",
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("The message is no longer kept."))?;
    let (source, headers, body): (String, Value, Vec<u8>) = (row.get(0), row.get(3), row.get(4));
    let data = contents(&body, headers["content-type"].as_str().unwrap_or_default());
    let event = json!({"id": row.get::<_, Option<String>>(1).unwrap_or_else(|| id.into()), "type": row.get::<_, String>(2), "time": row.get::<_, DateTime<Utc>>(5), "source": source, "data": data});
    trigger["name"] = source.into();
    let headers = headers
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(|(name, value)| Some((name.clone(), value.as_str()?.to_owned())))
        .collect();
    Ok(Given {
        headers,
        body: body.into(),
        event: Some(event),
        ..Given::json(&Value::Null, trigger)
    })
}

/// Lets go of old messages; one whose function has not run yet stays.
pub async fn sweep(app: &App) -> Result<()> {
    app.db()
        .await?
        .execute(
            "DELETE FROM fn.received r USING (SELECT id, row_number() \
             OVER (PARTITION BY source, refused IS NOT NULL ORDER BY id DESC) AS n, refused IS \
             NOT NULL AS refused, at FROM fn.received) o
        WHERE o.id = r.id AND (o.at < now() - interval '30 days' OR n > CASE WHEN \
             o.refused THEN $1::bigint ELSE $2::bigint END) AND NOT EXISTS (SELECT 1 FROM \
             pb.jobs j WHERE j.id = r.job AND j.state IN ('waiting', 'running'))",
            &[&KEPT_REFUSED, &KEPT],
        )
        .await?;
    Ok(())
}
