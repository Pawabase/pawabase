//! One round of measuring: the programs, realtime, and Postgres.

use std::{collections::HashMap, time::Instant};

use chrono::Utc;
use deadpool_postgres::GenericClient;
use kernel::App;

use super::{
    Measured, keep,
    program::{Program, memory_limit_mb, programs},
};

/// What Postgres counts from its start. We show how much each grew in a second.
const POSTGRES_COUNTERS: [&str; 6] = [
    "xact_commit",
    "xact_rollback",
    "tup_returned",
    "tup_inserted",
    "tup_updated",
    "deadlocks",
];

/// What the round before found. Counters only ever grow, so a number is the difference to it.
#[derive(Default)]
pub struct Before {
    at: Option<Instant>,
    /// Seconds of processor time, by process.
    cpu: HashMap<u32, f64>,
    postgres: HashMap<&'static str, f64>,
    realtime: HashMap<&'static str, f64>,
}

/// Measures everything once and writes it down.
pub async fn collect(app: &App, before: &mut Before) -> kernel::Result<()> {
    // Seconds since the last round; none the first time, when there is nothing to compare with.
    let passed = before.at.map(|at| at.elapsed().as_secs_f64());
    before.at = Some(Instant::now());
    let mut measured = Measured::new();
    measure_programs(&mut measured, before, passed);
    measure_realtime(&mut measured, before, app);
    let client = app.db().await?;
    measure_postgres(&client, &mut measured, before, passed).await?;
    keep(&client, Utc::now(), measured).await
}

fn add(measured: &mut Measured, source: &str, name: &str, value: f64) {
    measured.push((source.into(), name.into(), value));
}

fn measure_programs(measured: &mut Measured, before: &mut Before, passed: Option<f64>) {
    for (source, pid) in programs() {
        add(measured, source, "up", 1.0);
        let Some(program) = Program::read(pid) else {
            continue;
        };
        add(measured, source, "memory_mb", program.memory_mb);
        add(measured, source, "threads", program.threads);
        add(measured, source, "open_files", program.files);
        if let Some(limit) = memory_limit_mb() {
            add(measured, source, "memory_limit_mb", limit);
        }
        if let (Some(passed), Some(was)) = (passed, before.cpu.get(&pid)) {
            let percent = (program.cpu - was) / passed * 100.0;
            add(measured, source, "cpu_percent", percent.max(0.0));
        }
        before.cpu.insert(pid, program.cpu);
    }
}

fn measure_realtime(measured: &mut Measured, before: &mut Before, app: &App) {
    for (name, value) in realtime::numbers(app) {
        // How many are connected is a number of now; the others are counters.
        let value = if name == "realtime_connections" {
            value
        } else {
            (value - before.realtime.insert(name, value).unwrap_or(0.0)).max(0.0)
        };
        add(measured, "realtime", name, value);
    }
}

async fn measure_postgres(
    client: &impl GenericClient,
    measured: &mut Measured,
    before: &mut Before,
    passed: Option<f64>,
) -> kernel::Result<()> {
    // The columns from the fifth on are in the order of POSTGRES_COUNTERS.
    let row = client
        .query_one(
            "SELECT numbackends::float8, pg_database_size(datid)::float8,
                blks_hit::float8, blks_read::float8,
                xact_commit::float8, xact_rollback::float8, tup_returned::float8,
                tup_inserted::float8, tup_updated::float8, deadlocks::float8
            FROM pg_stat_database WHERE datname = current_database()",
            &[],
        )
        .await?;
    add(measured, "postgres", "up", 1.0);
    add(measured, "postgres", "postgres.connections", row.get(0));
    add(measured, "postgres", "postgres.size_bytes", row.get(1));

    // How much of what was read was in memory already.
    let (hit, read): (f64, f64) = (row.get(2), row.get(3));
    let hits = hit - before.postgres.insert("hit", hit).unwrap_or(0.0);
    let reads = read - before.postgres.insert("read", read).unwrap_or(0.0);
    if hits + reads > 0.0 {
        let percent = hits / (hits + reads) * 100.0;
        add(measured, "postgres", "postgres.cache_hit_percent", percent);
    }

    for (index, name) in POSTGRES_COUNTERS.into_iter().enumerate() {
        let now: f64 = row.get(index + 4);
        let was = before.postgres.insert(name, now);
        if let (Some(was), Some(passed)) = (was, passed) {
            let per_second = ((now - was) / passed).max(0.0);
            add(
                measured,
                "postgres",
                &format!("postgres.{name}_per_s"),
                per_second,
            );
        }
    }
    Ok(())
}
