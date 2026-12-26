//! Counts for the project's overview.

use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::Result;
use serde_json::{Value, json};

pub struct Database {
    pub bytes: i64,
    pub connections: i64,
}

pub struct Jobs {
    pub waiting: i64,
    pub running: i64,
    pub failed_today: i64,
}

/// How large the database is, and how many connections are open to it.
pub async fn database(client: &impl GenericClient) -> Result<Database> {
    let row = client
        .query_one(
            "SELECT pg_database_size(current_database())::bigint,
                (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database())::bigint",
            &[],
        )
        .await?;
    Ok(Database {
        bytes: row.get(0),
        connections: row.get(1),
    })
}

/// How many rows a table of another part has. Zero when the table is not there.
///
/// `table` goes into the statement as it is, so it must only ever come from our own code.
pub async fn rows_in(client: &impl GenericClient, table: &str) -> Result<i64> {
    let there: bool = client
        .query_one("SELECT to_regclass($1) IS NOT NULL", &[&table])
        .await?
        .get(0);
    if !there {
        return Ok(0);
    }
    let count = client
        .query_one(&format!("SELECT count(*)::bigint FROM {table}"), &[])
        .await?;
    Ok(count.get(0))
}

/// Work that waits, runs, and failed since midnight.
pub async fn jobs(client: &impl GenericClient) -> Result<Jobs> {
    let row = client
        .query_one(
            "SELECT count(*) FILTER (WHERE state = 'waiting'),
                count(*) FILTER (WHERE state = 'running'),
                (SELECT count(*) FROM pb.jobs
                    WHERE finished_at >= date_trunc('day', now()) AND state = 'failed')
            FROM pb.jobs WHERE state IN ('waiting', 'running')",
            &[],
        )
        .await?;
    Ok(Jobs {
        waiting: row.get(0),
        running: row.get(1),
        failed_today: row.get(2),
    })
}

/// The last sixty minutes of requests, one entry for each minute, quiet ones included.
pub async fn last_hour(client: &impl GenericClient) -> Result<Vec<Value>> {
    let rows = client
        .query(
            // The series gives a row to a minute nobody asked anything in.
            "SELECT m, coalesce(c.count, 0), coalesce(c.errors, 0),
                coalesce(c.ms / nullif(c.count, 0), 0)
            FROM generate_series(date_trunc('minute', now()) - interval '59 minutes',
                date_trunc('minute', now()), interval '1 minute') m
            LEFT JOIN control.minutes c ON c.minute = m
            ORDER BY m",
            &[],
        )
        .await?;
    Ok(rows
        .iter()
        .map(|row| {
            json!({
                "minute": row.get::<_, DateTime<Utc>>(0),
                "count": row.get::<_, i64>(1),
                "errors": row.get::<_, i64>(2),
                "ms": row.get::<_, i64>(3),
            })
        })
        .collect())
}
