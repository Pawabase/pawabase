//! Failures, the same ones together: what Studio lists as errors.

use std::{collections::HashMap, sync::LazyLock};

use crate::engine::{Result, crypto::sha256, trace};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use regex::Regex;
use serde_json::{Value, json};

use super::lines::part;
use crate::control::request_log::{
    line::Line,
    naming::{known_as, route_of},
};

/// What differs between two messages of the same failure: ids, numbers and quoted words.
static VARYING: LazyLock<Option<Regex>> = LazyLock::new(|| {
    Regex::new(
        r#"0x[0-9a-fA-F]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|\b\w*\d\w{11,}\b|\d+(\.\d+)?|'[^']*'|"[^"]*""#,
    )
    .ok()
});

const LONGEST_TITLE: usize = 200;
const LONGEST_MESSAGE: usize = 4000;

/// A failure, and how often it happened in this write.
struct Failure {
    kind: &'static str,
    title: String,
    service: String,
    count: i64,
    first: DateTime<Utc>,
    last: DateTime<Utc>,
    /// One of the times it happened, to look into.
    sample: Value,
}

/// Failures by their fingerprint: a hash of what makes two of them the same.
#[derive(Default)]
struct Failures(HashMap<String, Failure>);

impl Failures {
    fn add(&mut self, fingerprint: &str, at: DateTime<Utc>, failure: impl FnOnce() -> Failure) {
        let failure = self.0.entry(sha256(fingerprint)).or_insert_with(failure);
        failure.count += 1;
        failure.last = at;
    }
}

/// Adds requests that failed and lines that say `error` to the failures in the database.
pub async fn errors(
    client: &impl GenericClient,
    lines: &[Line],
    said: &[trace::Line],
) -> Result<()> {
    let mut failures = Failures::default();
    for line in lines.iter().filter(|line| line.status >= 500) {
        let service = known_as(line.service);
        let route = route_of(&line.path);
        let fingerprint = format!("request {service} {} {route} {}", line.method, line.status);
        failures.add(&fingerprint, line.at, || Failure {
            kind: "request",
            title: format!("{} {route} answered {}", line.method, line.status),
            service: service.into(),
            count: 0,
            first: line.at,
            last: line.at,
            sample: json!({
                "path": line.path,
                "status": line.status,
                "request_id": line.id,
                "duration_ms": f64::from(line.us) / 1000.0,
                "message": line.error,
            }),
        });
    }
    for line in said.iter().filter(|line| line.level == "error") {
        let title = title_of(&line.message);
        let same = VARYING
            .as_ref()
            .map_or(title.clone(), |varying| varying.replace_all(&title, "?").into_owned());
        let fingerprint = format!("log {} {same}", line.source);
        failures.add(&fingerprint, line.ts, || Failure {
            kind: "log",
            title,
            service: part(&line.source).into(),
            count: 0,
            first: line.ts,
            last: line.ts,
            sample: json!({
                "message": line.message.chars().take(LONGEST_MESSAGE).collect::<String>(),
                "request_id": line.request,
            }),
        });
    }
    for (fingerprint, failure) in failures.0 {
        keep(client, &fingerprint, &failure).await?;
    }
    Ok(())
}

/// The first line that says something.
fn title_of(message: &str) -> String {
    message
        .lines()
        .find(|line| !line.trim().is_empty())
        .unwrap_or("(empty)")
        .trim()
        .chars()
        .take(LONGEST_TITLE)
        .collect()
}

/// Adds to the failure in the database, or makes it. One that somebody marked as resolved opens
/// again when it comes back, and is marked as having done so.
async fn keep(client: &impl GenericClient, fingerprint: &str, failure: &Failure) -> Result<()> {
    let id: i64 = client
        .query_one(
            "INSERT INTO control.error_groups AS g
                (fingerprint, kind, title, service, n, first_seen, last_seen, sample)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (fingerprint) DO UPDATE SET n = g.n + excluded.n,
                last_seen = greatest(g.last_seen, excluded.last_seen),
                sample = excluded.sample,
                title = excluded.title,
                status = CASE WHEN g.status = 'resolved' AND excluded.last_seen > g.resolved_at
                    THEN 'open' ELSE g.status END,
                regressed_at = CASE WHEN g.status = 'resolved'
                    AND excluded.last_seen > g.resolved_at
                    THEN now() ELSE g.regressed_at END
            RETURNING id",
            &[
                &fingerprint,
                &failure.kind,
                &failure.title,
                &failure.service,
                &failure.count,
                &failure.first,
                &failure.last,
                &failure.sample,
            ],
        )
        .await?
        .get(0);
    client
        .execute(
            "INSERT INTO control.error_hours AS h
            VALUES ($1, date_trunc('hour', $2::timestamptz), $3)
            ON CONFLICT (group_id, bucket) DO UPDATE SET n = h.n + excluded.n",
            &[&id, &failure.last, &failure.count],
        )
        .await?;
    Ok(())
}
