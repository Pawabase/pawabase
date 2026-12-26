//! The clock: functions that run every so often, or at the times of a cron expression.
//!
//! When a function runs next is in the database, and taking a schedule and planning its next time are one transaction: with several servers one of them has it.

use std::{str::FromStr, sync::Arc, time::Duration};
use chrono::{DateTime, TimeDelta, Utc};
use chrono_tz::Tz;
use croner::Cron;
use kernel::{App, Error, Result, jobs::{Jobs, NewJob}};
use serde_json::{Value, json};
use crate::queue::KIND;

pub const SHORTEST: i32 = 10;
pub const LONGEST: i32 = 31 * 24 * 3600;

pub fn cron(text: &str) -> Result<Cron> {
    let wrong = || Error::invalid("That is not a cron expression: five parts, such as 0 9 * * 1.").code("invalid_cron");
    if text.split_whitespace().count() != 5 || text.len() > 100 { return Err(wrong()); }
    Cron::from_str(text).map_err(|_| wrong())
}
pub fn zone(name: &str) -> Result<Tz> { name.parse().map_err(|_| Error::invalid(format!("There is no time zone called \"{name}\".")).code("invalid_timezone")) }
/// The first time after `after`: what was missed in between is not made up for one by one.
pub fn next(expression: Option<&str>, every: Option<i32>, timezone: &str, planned: Option<DateTime<Utc>>, after: DateTime<Utc>) -> Result<DateTime<Utc>> {
    if let Some(every) = every {
        let (every, from) = (i64::from(every.max(1)), planned.unwrap_or(after));
        // keeps its rhythm, however late it is
        let steps = ((after - from).num_seconds().div_euclid(every) + 1).max(1);
        return Ok(from + TimeDelta::seconds(steps * every));
    }
    let after = after.with_timezone(&zone(timezone)?);
    cron(expression.unwrap_or_default())?.find_next_occurrence(&after, false).map(|t| t.to_utc()).map_err(|_| Error::invalid("That time never comes.").code("invalid_cron"))
}

pub async fn run(app: Arc<App>) {
    loop {
        match tick(&app).await {
            Ok(0) => tokio::time::sleep(Duration::from_millis(1000)).await,
            Ok(_) => app.jobs.wake(),
            Err(error) => { tracing::error!(%error, "schedules could not be looked at; trying again"); tokio::time::sleep(Duration::from_secs(5)).await; }
        }
    }
}
async fn tick(app: &App) -> Result<usize> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let due = tx.prepare_cached("SELECT id, function, cron, every, timezone, data, next_at, now(), EXISTS (SELECT 1 FROM pb.jobs j WHERE j.id = t.last_job AND j.state IN ('waiting', 'running'))
        FROM fn.triggers t WHERE enabled AND kind = 'schedule' AND next_at <= now() ORDER BY next_at LIMIT 100 FOR UPDATE OF t SKIP LOCKED").await?;
    let rows = tx.query(&due, &[]).await?;
    for row in &rows {
        let (id, function, at, now): (String, String, DateTime<Utc>, DateTime<Utc>) = (row.get(0), row.get(1), row.get(6), row.get(7));
        let next = match next(row.get(2), row.get(3), row.get(4), Some(at), now) {
            Ok(next) => Some(next),
            Err(error) => { tracing::error!(function, %error, "a schedule has no next time"); None }
        };
        // its last run is still going: this time is skipped
        let job = if row.get(8) { None } else {
            let data: Option<Value> = row.get(5);
            Jobs::enqueue(&tx, &NewJob { started_by: "schedule".into(), unique_key: Some(format!("{id}:{}", at.timestamp())), ..NewJob::new(KIND, function, json!({"data": data, "schedule": id})) }).await?
        };
        tx.execute("UPDATE fn.triggers SET next_at = $2, last_job = coalesce($3, last_job), last_at = CASE WHEN $3::text IS NULL THEN last_at ELSE now() END WHERE id = $1", &[&id, &next, &job]).await?;
    }
    tx.commit().await?;
    Ok(rows.len())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn at(text: &str) -> DateTime<Utc> { text.parse().unwrap() }
    #[test]
    fn times() {
        assert_eq!(next(Some("0 9 * * 1"), None, "Africa/Lagos", None, at("2026-12-26T12:00:00Z")).unwrap(), at("2026-12-28T08:00:00Z"));
        // Berlin goes to summer time on 2027-03-28 at 2:00
        assert_eq!(next(Some("0 9 * * *"), None, "Europe/Berlin", None, at("2027-03-27T12:00:00Z")).unwrap(), at("2027-03-28T07:00:00Z"));
        // three hours late: once, and then in rhythm
        assert_eq!(next(None, Some(3600), "UTC", Some(at("2026-01-01T00:00:00Z")), at("2026-01-01T03:10:00Z")).unwrap(), at("2026-01-01T04:00:00Z"));
        assert!(cron("* * * * * *").is_err() && cron("99 * * * *").is_err() && zone("Mars/Base").is_err());
        assert!(next(Some("0 0 30 2 *"), None, "UTC", None, at("2026-01-01T00:00:00Z")).is_err());
    }
}
