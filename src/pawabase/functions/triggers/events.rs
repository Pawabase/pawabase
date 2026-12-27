//! From what happened to the functions and webhooks that wait for it.

use std::sync::Arc;

use crate::engine::App;
use crate::engine::events::{DEEPEST, Event, Sink};
use crate::engine::jobs::{Jobs, NewJob};
use deadpool_postgres::Transaction;
use serde_json::json;

use crate::functions::names::matches;
use crate::functions::queue;
use crate::functions::state::of;
use crate::functions::webhooks::sending;

/// Plans a run or a delivery for everything that waits for an event.
pub struct StartFunctions;

#[async_trait::async_trait]
impl Sink for StartFunctions {
    async fn plan(
        &self,
        app: &Arc<App>,
        events: &[Event],
        tx: &Transaction<'_>,
    ) -> anyhow::Result<()> {
        let listening = of(app)?.listening(app).await?;
        let mut jobs = Vec::new();
        for event in events {
            let started = |kind, target: &str, payload| NewJob {
                started_by: event.kind.clone(),
                event_id: Some(event.id.clone()),
                depth: event.depth,
                ..NewJob::new(kind, target, payload)
            };
            let about = json!({
                "id": event.id,
                "type": event.kind,
                "time": event.created_at,
                "actor": event.actor,
                "data": event.data
            });
            for (function, _) in
                listening.triggers.iter().filter(|(_, pattern)| matches(&event.kind, pattern))
            {
                if event.depth > DEEPEST {
                    tracing::warn!(
                        function,
                        event = event.kind,
                        "stopped: functions set each other off {DEEPEST} times in a row"
                    );
                    continue;
                }
                jobs.push(started(queue::RUN_JOB, function, json!({"event": about})));
            }
            for (endpoint, _) in listening.endpoints.iter().filter(|(_, patterns)| {
                patterns.iter().any(|pattern| matches(&event.kind, pattern))
            }) {
                jobs.push(NewJob {
                    max_attempts: sending::TRIES,
                    ..started(
                        sending::DELIVERY_JOB,
                        endpoint,
                        sending::message(&event.id, &event.kind, event.created_at, &event.data),
                    )
                });
            }
        }
        // sent together, not one after the other
        futures::future::try_join_all(jobs.iter().map(|job| Jobs::enqueue(tx, job))).await?;
        Ok(())
    }
}
