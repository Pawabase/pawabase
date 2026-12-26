//! The request log: gathered in memory, written once a second.

use std::{collections::BTreeMap, sync::{Arc, Mutex}, time::Duration};
use chrono::{DateTime, DurationRound, TimeDelta, Utc};
use kernel::App;

/// More than this in a second is counted but not kept line by line.
const MOST: usize = 5000;
pub struct Line { pub at: DateTime<Utc>, pub id: String, pub service: &'static str, pub method: String, pub path: String, pub status: u16, pub ms: i32, pub ip: String, pub actor: Option<String>, pub agent: Option<String>, pub error: Option<String> }
#[derive(Default)] struct Held { lines: Vec<Line>, minutes: BTreeMap<DateTime<Utc>, (i64, i64, i64)> }
#[derive(Default)] pub struct Log(Mutex<Held>);

impl Log {
    pub fn start(app: &Arc<App>) -> Arc<Self> {
        let log = Arc::new(Self::default());
        tokio::spawn({ let (log, app) = (log.clone(), app.clone()); async move { loop { tokio::time::sleep(Duration::from_secs(1)).await; log.finish(&app).await; } } });
        tokio::spawn({ let app = app.clone(); async move { loop { tokio::time::sleep(Duration::from_secs(300)).await; if let Err(error) = tidy(&app).await { tracing::warn!(%error, "the request log could not be tidied"); } } } });
        log
    }
    pub fn write(&self, line: Line) {
        let mut held = self.0.lock().unwrap_or_else(|e| e.into_inner());
        let minute = line.at.duration_trunc(TimeDelta::minutes(1)).unwrap_or(line.at);
        let m = held.minutes.entry(minute).or_default();
        *m = (m.0 + 1, m.1 + i64::from(line.status >= 500), m.2 + i64::from(line.ms));
        if held.lines.len() < MOST { held.lines.push(line); }
    }
    /// Writes down what is held. When the database is away it is lost: the log must not fill the memory.
    pub async fn finish(&self, app: &App) {
        let held = std::mem::take(&mut *self.0.lock().unwrap_or_else(|e| e.into_inner()));
        if held.minutes.is_empty() { return; }
        if let Err(error) = keep(app, held).await { tracing::warn!(%error, "requests could not be logged"); }
    }
}
async fn keep(app: &App, held: Held) -> kernel::Result<()> {
    let l = &held.lines;
    macro_rules! all { ($f:expr) => { l.iter().map($f).collect::<Vec<_>>() } }
    let client = app.db().await?;
    let sql = client.prepare_cached("INSERT INTO control.requests (at, request, service, method, path, status, ms, ip, actor, agent, error) SELECT * FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::text[], $5::text[], $6::int[], $7::int[], $8::text[], $9::text[], $10::text[], $11::text[])").await?;
    client.execute(&sql, &[&all!(|l| l.at), &all!(|l| &l.id), &all!(|l| l.service), &all!(|l| &l.method), &all!(|l| &l.path), &all!(|l| i32::from(l.status)), &all!(|l| l.ms), &all!(|l| &l.ip), &all!(|l| l.actor.as_deref()), &all!(|l| l.agent.as_deref()), &all!(|l| l.error.as_deref())]).await?;
    for (minute, (count, errors, ms)) in held.minutes {
        client.execute("INSERT INTO control.minutes AS m VALUES ($1, $2, $3, $4) ON CONFLICT (minute) DO UPDATE SET count = m.count + excluded.count, errors = m.errors + excluded.errors, ms = m.ms + excluded.ms", &[&minute, &count, &errors, &ms]).await?;
    }
    Ok(())
}
/// A week, and at most a million lines.
async fn tidy(app: &App) -> kernel::Result<()> {
    let client = app.db().await?;
    client.execute("DELETE FROM control.requests WHERE at < now() - interval '7 days' OR id < (SELECT max(id) - 1000000 FROM control.requests)", &[]).await?;
    client.execute("DELETE FROM control.minutes WHERE minute < now() - interval '30 days'", &[]).await?;
    Ok(())
}
