//! What happened: written down with the change itself (`pb.events`), then told to whoever listens.
//!
//! A [`Sink`] plans work inside the transaction that ticks events off, so an event is planned exactly once. After it is through, the same events go out on
//! [`Events::listen`], for what may be missed: realtime.

use std::{sync::{Arc, RwLock}, time::Duration};
use chrono::{DateTime, Utc};
use deadpool_postgres::{GenericClient, Transaction};
use serde::Serialize;
use serde_json::Value;
use tokio::sync::{Notify, broadcast};
use crate::{App, Result};

/// Functions that set each other off are stopped here.
pub const DEEPEST: i32 = 5;
const BATCH: i64 = 200;

#[derive(Clone, Debug, Serialize)]
pub struct Event { pub id: String, #[serde(rename = "type")] pub kind: String, pub data: Value, pub actor: Option<String>, #[serde(skip)] pub depth: i32, pub created_at: DateTime<Utc> }

#[async_trait::async_trait]
pub trait Sink: Send + Sync {
    /// Put the work these events ask for into the queue. An error leaves the events for the next try.
    async fn plan(&self, app: &Arc<App>, events: &[Event], tx: &Transaction<'_>) -> anyhow::Result<()>;
}

pub struct Events { wake: Notify, sinks: RwLock<Vec<Arc<dyn Sink>>>, out: broadcast::Sender<Arc<Event>> }
impl Default for Events { fn default() -> Self { Self { wake: Notify::new(), sinks: RwLock::default(), out: broadcast::channel(4096).0 } } }
impl Events {
    pub fn sink(&self, sink: impl Sink + 'static) { self.sinks.write().unwrap().push(Arc::new(sink)); }
    pub fn listen(&self) -> broadcast::Receiver<Arc<Event>> { self.out.subscribe() }
    /// Something was written: look now, not at the next tick.
    pub fn wake(&self) { self.wake.notify_one(); }

    /// Writes an event down. Call [`Events::wake`] once it is committed.
    pub async fn emit(client: &impl GenericClient, kind: &str, data: &Value, actor: Option<&str>, depth: i32) -> Result<String> {
        let id = crate::id();
        client.execute("INSERT INTO pb.events (id, type, data, actor, depth) VALUES ($1, $2, $3, $4, $5)", &[&id, &kind, data, &actor, &depth]).await?;
        Ok(id)
    }

    pub async fn run(app: Arc<App>) {
        loop {
            match Self::send(&app).await {
                Ok(n) if n as i64 == BATCH => continue,
                Ok(_) => {}
                Err(error) => { tracing::error!(error = %format!("{error:#}"), "events could not be sent; trying again"); tokio::time::sleep(Duration::from_secs(2)).await; }
            }
            // changes made with SQL from elsewhere wake nobody
            let _ = tokio::time::timeout(Duration::from_millis(1000), app.events.wake.notified()).await;
        }
    }
    async fn send(app: &Arc<App>) -> anyhow::Result<usize> {
        let mut client = app.db().await?;
        let tx = client.transaction().await?;
        let sql = "WITH next AS (SELECT seq FROM pb.events WHERE sent_at IS NULL ORDER BY seq LIMIT $1 FOR UPDATE SKIP LOCKED)
                   UPDATE pb.events e SET sent_at = now() FROM next WHERE e.seq = next.seq RETURNING e.seq, e.id, e.type, e.data, e.actor, e.depth, e.created_at";
        let mut rows = tx.query(&tx.prepare_cached(sql).await?, &[&BATCH]).await?;
        if rows.is_empty() { return Ok(0); }
        rows.sort_by_key(|r| r.get::<_, i64>(0));
        let events: Vec<Event> = rows.iter().map(|r| Event { id: r.get(1), kind: r.get(2), data: r.get(3), actor: r.get(4), depth: r.get(5), created_at: r.get(6) }).collect();
        let sinks = app.events.sinks.read().unwrap().clone();
        for sink in sinks { sink.plan(app, &events, &tx).await?; }
        tx.commit().await?;
        app.jobs.wake();
        let n = events.len();
        for event in events { let _ = app.events.out.send(Arc::new(event)); }
        Ok(n)
    }
}
