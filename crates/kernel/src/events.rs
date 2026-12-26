//! What happened: written down with the change itself (`pb.events`), then told to whoever listens.
//!
//! There are two ways to hear of an event:
//!
//! - A [`Sink`] plans work inside the transaction that ticks events off, so an event is planned
//!   exactly once. Functions and webhooks start this way.
//! - [`Events::listen`] gets the same events after that is through, for what may be missed:
//!   realtime.

use std::{
    sync::{Arc, RwLock},
    time::Duration,
};

use chrono::{DateTime, Utc};
use deadpool_postgres::{GenericClient, Transaction};
use serde::Serialize;
use serde_json::Value;
use tokio::sync::{Notify, broadcast};

use crate::{App, Result};

/// Functions that set each other off are stopped here.
pub const DEEPEST: i32 = 5;
/// How many events are sent at once.
const BATCH: i64 = 200;
/// How many events wait for a slow listener before it misses some.
const HELD: usize = 4096;
/// How often to look when nobody wakes us.
const TICK: Duration = Duration::from_millis(1000);

#[derive(Clone, Debug, Serialize)]
pub struct Event {
    pub id: String,
    /// What happened, as `thing.done`: `orders.created`.
    #[serde(rename = "type")]
    pub kind: String,
    pub data: Value,
    pub actor: Option<String>,
    /// How many functions and events led here.
    #[serde(skip)]
    pub depth: i32,
    pub created_at: DateTime<Utc>,
}

/// Turns events into work. The part it belongs to registers it with [`Events::sink`].
#[async_trait::async_trait]
pub trait Sink: Send + Sync {
    /// Put the work these events ask for into the queue, with `tx`. An error leaves the events for
    /// the next try.
    async fn plan(
        &self,
        app: &Arc<App>,
        events: &[Event],
        tx: &Transaction<'_>,
    ) -> anyhow::Result<()>;
}

pub struct Events {
    wake: Notify,
    sinks: RwLock<Vec<Arc<dyn Sink>>>,
    out: broadcast::Sender<Arc<Event>>,
}

impl Default for Events {
    fn default() -> Self {
        Self {
            wake: Notify::new(),
            sinks: RwLock::default(),
            out: broadcast::channel(HELD).0,
        }
    }
}

impl Events {
    pub fn sink(&self, sink: impl Sink + 'static) {
        self.sinks.write().unwrap().push(Arc::new(sink));
    }

    pub fn listen(&self) -> broadcast::Receiver<Arc<Event>> {
        self.out.subscribe()
    }

    /// Something was written: look now, not at the next tick.
    pub fn wake(&self) {
        self.wake.notify_one();
    }

    /// Writes an event down and gives back its id. Pass the transaction of what happened, so that
    /// neither is there without the other, and call [`Events::wake`] once it is committed.
    pub async fn emit(
        client: &impl GenericClient,
        kind: &str,
        data: &Value,
        actor: Option<&str>,
        depth: i32,
    ) -> Result<String> {
        let id = crate::id();
        client
            .execute(
                "INSERT INTO pb.events (id, type, data, actor, depth) VALUES ($1, $2, $3, $4, $5)",
                &[&id, &kind, data, &actor, &depth],
            )
            .await?;
        Ok(id)
    }

    /// Sends what was written down, until the program ends.
    pub async fn run(app: Arc<App>) {
        loop {
            match Self::send(&app).await {
                // There may be more.
                Ok(sent) if sent as i64 == BATCH => continue,
                Ok(_) => {}
                Err(error) => {
                    tracing::error!(
                        error = %format!("{error:#}"),
                        "events could not be sent; trying again"
                    );
                    tokio::time::sleep(Duration::from_secs(2)).await;
                }
            }
            // Changes made with SQL from elsewhere wake nobody.
            let _ = tokio::time::timeout(TICK, app.events.wake.notified()).await;
        }
    }

    /// Sends one batch and gives back how many were in it.
    async fn send(app: &Arc<App>) -> anyhow::Result<usize> {
        let mut client = app.db().await?;
        let tx = client.transaction().await?;
        // SKIP LOCKED: servers that look at the same moment each take others.
        let statement = tx
            .prepare_cached(
                "WITH next AS (
                    SELECT seq FROM pb.events WHERE sent_at IS NULL
                    ORDER BY seq LIMIT $1 FOR UPDATE SKIP LOCKED
                )
                UPDATE pb.events e SET sent_at = now() FROM next WHERE e.seq = next.seq
                RETURNING e.seq, e.id, e.type, e.data, e.actor, e.depth, e.created_at",
            )
            .await?;
        let mut rows = tx.query(&statement, &[&BATCH]).await?;
        if rows.is_empty() {
            return Ok(0);
        }
        // An UPDATE gives its rows back in any order.
        rows.sort_by_key(|row| row.get::<_, i64>(0));
        let events: Vec<Event> = rows
            .iter()
            .map(|row| Event {
                id: row.get(1),
                kind: row.get(2),
                data: row.get(3),
                actor: row.get(4),
                depth: row.get(5),
                created_at: row.get(6),
            })
            .collect();
        let sinks = app.events.sinks.read().unwrap().clone();
        for sink in sinks {
            sink.plan(app, &events, &tx).await?;
        }
        tx.commit().await?;
        app.jobs.wake();
        let sent = events.len();
        for event in events {
            // An error only says that nobody listens.
            let _ = app.events.out.send(Arc::new(event));
        }
        Ok(sent)
    }
}
