//! From what happened to the functions and webhooks that wait for it.

use std::sync::Arc;
use deadpool_postgres::Transaction;
use kernel::{App, events::{DEEPEST, Event, Sink}, jobs::{Jobs, NewJob}};
use serde_json::json;
use crate::{names::matches, queue, state::of, webhooks::outgoing};

pub struct Plan;
#[async_trait::async_trait]
impl Sink for Plan {
    async fn plan(&self, app: &Arc<App>, events: &[Event], tx: &Transaction<'_>) -> anyhow::Result<()> {
        let listening = of(app)?.listening(app).await?;
        let mut jobs = Vec::new();
        for event in events {
            let started = |kind, target: &str, payload| NewJob { started_by: event.kind.clone(), event_id: Some(event.id.clone()), depth: event.depth, ..NewJob::new(kind, target, payload) };
            let about = json!({"id": event.id, "type": event.kind, "time": event.created_at, "actor": event.actor, "data": event.data});
            for (function, _) in listening.triggers.iter().filter(|(_, pattern)| matches(&event.kind, pattern)) {
                if event.depth > DEEPEST { tracing::warn!(function, event = event.kind, "stopped: functions set each other off {DEEPEST} times in a row"); continue; }
                jobs.push(started(queue::KIND, function, json!({"event": about})));
            }
            for (endpoint, _) in listening.endpoints.iter().filter(|(_, patterns)| patterns.iter().any(|pattern| matches(&event.kind, pattern))) {
                jobs.push(NewJob { max_attempts: outgoing::TRIES, ..started(outgoing::KIND, endpoint, outgoing::message(&event.id, &event.kind, event.created_at, &event.data)) });
            }
        }
        // sent together, not one after the other
        futures::future::try_join_all(jobs.iter().map(|job| Jobs::enqueue(tx, job))).await?;
        Ok(())
    }
}
