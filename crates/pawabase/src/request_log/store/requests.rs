//! Requests, and their counts by the minute, by part and by key.

use std::collections::HashMap;

use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::Result;
use serde_json::{Value, json};

use super::column;
use crate::request_log::{
    Held, Minute,
    line::{Line, Sum},
    naming::{known_as, route_of},
    start_of,
};

/// More lines than this in one write are counted but not kept.
pub const MOST_LINES: usize = 5000;
/// In a write with more lines than this, only slow and failed requests keep their steps.
const BUSY: usize = 200;
/// Slow, in microseconds.
const SLOW: i32 = 100_000;

pub async fn requests(client: &impl GenericClient, held: &Held) -> Result<()> {
    // The minutes are always there when there are lines.
    if held.minutes.is_empty() {
        return Ok(());
    }
    keep_lines(client, &held.lines[..held.lines.len().min(MOST_LINES)]).await?;
    count_minutes(client, &held.minutes).await?;
    count_parts(client, &held.lines).await?;
    count_keys(client, &held.lines).await
}

async fn keep_lines(client: &impl GenericClient, lines: &[Line]) -> Result<()> {
    let busy = lines.len() > BUSY;
    let steps = |line: &Line| -> Option<Value> {
        let ordinary = line.status < 500 && line.us < SLOW;
        if line.spans.is_empty() || busy && ordinary {
            None
        } else {
            Some(json!({"spans": line.spans}))
        }
    };
    let statement = client
        .prepare_cached(
            "INSERT INTO control.requests (at, request, service, method, path, status, ms, ip,
                actor, agent, error, route, country, key_id, role, us, bytes_in, bytes_out,
                user_id, notes)
            SELECT * FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::text[],
                $5::text[], $6::int[], $7::int[], $8::text[], $9::text[], $10::text[],
                $11::text[], $12::text[], $13::text[], $14::text[], $15::text[], $16::int[],
                $17::bigint[], $18::bigint[], $19::text[], $20::jsonb[])",
        )
        .await?;
    client
        .execute(
            &statement,
            &[
                &column!(lines, |line| line.at),
                &column!(lines, |line| &line.id),
                &column!(lines, |line| line.service),
                &column!(lines, |line| &line.method),
                &column!(lines, |line| &line.path),
                &column!(lines, |line| i32::from(line.status)),
                &column!(lines, |line| line.us / 1000),
                &column!(lines, |line| &line.ip),
                &column!(lines, |line| line.actor.as_deref()),
                &column!(lines, |line| line.agent.as_deref()),
                &column!(lines, |line| line.error.as_deref()),
                &column!(lines, |line| route_of(&line.path)),
                &column!(lines, |line| line.country.as_deref()),
                &column!(lines, |line| line.key.as_deref()),
                &column!(lines, |line| line.role),
                &column!(lines, |line| line.us),
                &column!(lines, |line| line.bytes_in),
                &column!(lines, |line| line.bytes_out),
                &column!(lines, |line| line.user.as_deref()),
                &column!(lines, steps),
            ],
        )
        .await?;
    Ok(())
}

async fn count_minutes(
    client: &impl GenericClient,
    minutes: &HashMap<DateTime<Utc>, Minute>,
) -> Result<()> {
    for (at, minute) in minutes {
        client
            .execute(
                "INSERT INTO control.minutes AS m VALUES ($1, $2, $3, $4)
                ON CONFLICT (minute) DO UPDATE SET count = m.count + excluded.count,
                    errors = m.errors + excluded.errors, ms = m.ms + excluded.ms",
                &[at, &minute.count, &minute.errors, &minute.ms],
            )
            .await?;
    }
    Ok(())
}

/// By part of the server, minute and kind of status (2 for 2xx).
async fn count_parts(client: &impl GenericClient, lines: &[Line]) -> Result<()> {
    let mut sums: HashMap<(DateTime<Utc>, &str, i16), Sum> = HashMap::new();
    for line in lines {
        let key = (
            start_of(line.at, 1),
            known_as(line.service),
            (line.status / 100) as i16,
        );
        sums.entry(key).or_default().add(line);
    }
    for ((bucket, service, class), sum) in sums {
        let statement = client
            .prepare_cached(
                "INSERT INTO control.sums AS x VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                ON CONFLICT (bucket, service, cls) DO UPDATE SET n = x.n + excluded.n,
                    dur_us = x.dur_us + excluded.dur_us,
                    bytes_in = x.bytes_in + excluded.bytes_in,
                    bytes_out = x.bytes_out + excluded.bytes_out,
                    lat = control.plus(x.lat, excluded.lat)",
            )
            .await?;
        client
            .execute(
                &statement,
                &[
                    &bucket,
                    &service,
                    &class,
                    &sum.count,
                    &sum.us,
                    &sum.bytes_in,
                    &sum.bytes_out,
                    &sum.latency.to_vec(),
                ],
            )
            .await?;
    }
    Ok(())
}

/// How often each key was used, and when last.
async fn count_keys(client: &impl GenericClient, lines: &[Line]) -> Result<()> {
    let mut used: HashMap<&str, i64> = HashMap::new();
    for key in lines.iter().filter_map(|line| line.key.as_deref()) {
        *used.entry(key).or_default() += 1;
    }
    if used.is_empty() {
        return Ok(());
    }
    let (ids, counts): (Vec<&str>, Vec<i64>) = used.into_iter().unzip();
    client
        .execute(
            "UPDATE pb.api_keys k SET use_count = use_count + u.n, last_used_at = now()
            FROM unnest($1::text[], $2::bigint[]) u(id, n) WHERE k.id = u.id",
            &[&ids, &counts],
        )
        .await?;
    Ok(())
}
