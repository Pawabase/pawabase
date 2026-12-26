//! Numbers taken every half minute: what the program costs, how Postgres is doing, who is connected. And, once a minute, what is out of the ordinary.

use std::{collections::HashMap, sync::Arc, time::Duration};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::App;

const EVERY: Duration = Duration::from_secs(30);
type Taken = Vec<(String, String, f64)>;

pub async fn keep(client: &impl GenericClient, at: DateTime<Utc>, taken: Taken) -> kernel::Result<()> {
    if taken.is_empty() { return Ok(()); }
    client.execute("INSERT INTO control.metrics SELECT $1, * FROM unnest($2::text[], $3::text[], $4::float8[])", &[&at, &taken.iter().map(|t| &t.0).collect::<Vec<_>>(), &taken.iter().map(|t| &t.1).collect::<Vec<_>>(), &taken.iter().map(|t| t.2).collect::<Vec<_>>()]).await?;
    Ok(())
}
pub fn start(app: &Arc<App>) {
    let app = app.clone();
    tokio::spawn(async move {
        let mut before = Before::default();
        let mut turn = 0u32;
        loop {
            if let Err(error) = take(&app, &mut before).await { tracing::debug!(error = error.message, "numbers could not be taken"); }
            if turn % 2 == 1 && let Err(error) = notice(&app).await { tracing::debug!(error = error.message, "could not look for anything unusual"); }
            turn += 1;
            tokio::time::sleep(EVERY).await;
        }
    });
}
#[derive(Default)] struct Before { at: Option<std::time::Instant>, cpu: HashMap<u32, f64>, postgres: HashMap<&'static str, f64>, live: HashMap<&'static str, f64> }

async fn take(app: &App, before: &mut Before) -> kernel::Result<()> {
    let past = before.at.map(|at| at.elapsed().as_secs_f64());
    before.at = Some(std::time::Instant::now());
    let mut taken: Taken = Vec::new();
    let mut say = |source: &str, name: &str, value: f64| taken.push((source.into(), name.into(), value));
    for (source, pid) in programs() {
        say(source, "up", 1.0);
        let Some(p) = Program::read(pid) else { continue };
        say(source, "memory_mb", p.memory_mb);
        say(source, "threads", p.threads);
        say(source, "open_files", p.files);
        if let Some(limit) = limit_mb() { say(source, "memory_limit_mb", limit); }
        if let (Some(past), Some(was)) = (past, before.cpu.get(&pid)) { say(source, "cpu_percent", ((p.cpu - was) / past * 100.0).max(0.0)); }
        before.cpu.insert(pid, p.cpu);
    }
    for (name, value) in realtime::numbers(app) {
        if name == "realtime_connections" { say("realtime", name, value); } else { say("realtime", name, (value - before.live.insert(name, value).unwrap_or(0.0)).max(0.0)); }
    }
    let client = app.db().await?;
    let r = client.query_one("SELECT numbackends::float8, pg_database_size(datid)::float8, blks_hit::float8, blks_read::float8, xact_commit::float8, xact_rollback::float8, tup_returned::float8, tup_inserted::float8, tup_updated::float8, deadlocks::float8 FROM pg_stat_database WHERE datname = current_database()", &[]).await?;
    say("postgres", "up", 1.0);
    say("postgres", "postgres.connections", r.get(0));
    say("postgres", "postgres.size_bytes", r.get(1));
    let (hit, read): (f64, f64) = (r.get(2), r.get(3));
    let (hits, reads) = (hit - before.postgres.insert("hit", hit).unwrap_or(0.0), read - before.postgres.insert("read", read).unwrap_or(0.0));
    if hits + reads > 0.0 { say("postgres", "postgres.cache_hit_percent", hits / (hits + reads) * 100.0); }
    for (i, name) in ["xact_commit", "xact_rollback", "tup_returned", "tup_inserted", "tup_updated", "deadlocks"].into_iter().enumerate() {
        let now: f64 = r.get(i + 4);
        if let (Some(was), Some(past)) = (before.postgres.insert(name, now), past) { say("postgres", &format!("postgres.{name}_per_s"), ((now - was) / past).max(0.0)); }
    }
    keep(&client, Utc::now(), taken).await
}

struct Program { memory_mb: f64, threads: f64, files: f64, cpu: f64 }
/// This program, and the one that runs functions.
fn programs() -> Vec<(&'static str, u32)> {
    let me = std::process::id();
    let mut found = vec![("pawabase", me)];
    #[cfg(target_os = "linux")]
    if let Ok(all) = std::fs::read_dir("/proc") {
        found.extend(all.flatten().filter_map(|e| e.file_name().to_str()?.parse::<u32>().ok()).filter(|pid| stat(*pid).is_some_and(|s| s.get(1).and_then(|p| p.parse::<u32>().ok()) == Some(me))).take(1).map(|pid| ("functions", pid)));
    }
    found
}
/// What `/proc/<pid>/stat` says after the program's name.
#[cfg(target_os = "linux")]
fn stat(pid: u32) -> Option<Vec<String>> { Some(std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?.rsplit_once(')')?.1.split_whitespace().map(str::to_owned).collect()) }
impl Program {
    #[cfg(target_os = "linux")]
    fn read(pid: u32) -> Option<Self> {
        let stat = stat(pid)?;
        let at = |i: usize| stat.get(i).and_then(|v| v.parse::<f64>().ok()).unwrap_or(0.0);
        let status = std::fs::read_to_string(format!("/proc/{pid}/status")).ok()?;
        let kb = status.lines().find_map(|l| l.strip_prefix("VmRSS:")).and_then(|v| v.trim().trim_end_matches(" kB").trim().parse::<f64>().ok())?;
        // a hundred ticks a second, on every Linux there is
        Some(Self { memory_mb: kb / 1024.0, threads: at(17), files: std::fs::read_dir(format!("/proc/{pid}/fd")).map_or(0, Iterator::count) as f64, cpu: (at(11) + at(12)) / 100.0 })
    }
    #[cfg(not(target_os = "linux"))]
    fn read(pid: u32) -> Option<Self> {
        let out = std::process::Command::new("ps").args(["-o", "rss=,time=", "-p", &pid.to_string()]).output().ok()?;
        let text = String::from_utf8(out.stdout).ok()?;
        let mut parts = text.split_whitespace();
        let kb: f64 = parts.next()?.parse().ok()?;
        let cpu = parts.next()?.split(':').fold(0.0, |all, p| all * 60.0 + p.parse::<f64>().unwrap_or(0.0));
        Some(Self { memory_mb: kb / 1024.0, threads: 0.0, files: 0.0, cpu })
    }
}
fn limit_mb() -> Option<f64> { std::fs::read_to_string("/sys/fs/cgroup/memory.max").ok()?.trim().parse::<f64>().ok().map(|b| b / 1_048_576.0) }

struct Window { n: f64, bad: f64, slow_ms: f64 }
/// The last five minutes beside the project's own usual day, and addresses that behave like an attack.
async fn notice(app: &App) -> kernel::Result<()> {
    let client = app.db().await?;
    let mut found: Vec<(&str, String, &str, String)> = Vec::new();
    let rows = client.query("SELECT floor((extract(epoch FROM date_trunc('minute', now())) - 1 - extract(epoch FROM bucket)) / 300)::int, sum(n)::float8, coalesce(sum(n) FILTER (WHERE cls = 5), 0)::float8, (sum(dur_us) / greatest(sum(n), 1) / 1000)::float8
        FROM control.sums WHERE bucket >= now() - interval '1 day' AND bucket < date_trunc('minute', now()) GROUP BY 1", &[]).await?;
    let by: HashMap<i32, Window> = rows.iter().map(|r| (r.get(0), Window { n: r.get(1), bad: r.get(2), slow_ms: r.get(3) })).collect();
    let oldest = by.keys().copied().max().unwrap_or(0);
    // two hours are needed before "unusual" means anything
    if oldest >= 24 {
        let at = |i: i32| by.get(&i).map_or((0.0, 0.0, 0.0), |w| (w.n, w.bad / w.n.max(1.0), w.slow_ms));
        let (n, rate, slow) = at(0);
        let past: Vec<_> = (1..=oldest).map(at).collect();
        let (high, normal) = strange(n, past.iter().map(|p| p.0).collect(), 20.0);
        if high > 6.0 && n > 3.0 * normal { found.push(("traffic_spike", String::new(), "warning", format!("Traffic is {:.0}x normal", n / normal.max(1.0)))); }
        let busy: Vec<_> = past.iter().filter(|p| p.0 >= 10.0).collect();
        if n >= 20.0 && busy.len() >= 24 {
            let (high, _) = strange(rate, busy.iter().map(|p| p.1).collect(), 0.005);
            if high > 6.0 && rate >= 0.02 { found.push(("error_spike", String::new(), "critical", format!("{:.0}% of requests are failing", rate * 100.0))); }
            let (high, normal) = strange(slow, busy.iter().map(|p| p.2).collect(), 50.0);
            if high > 6.0 && slow > 2.0 * normal { found.push(("slow", String::new(), "warning", format!("Requests are much slower than usual: {slow:.0} ms on average, normally {normal:.0} ms"))); }
        }
    }
    for r in client.query("SELECT ip, count(*) FILTER (WHERE status IN (401, 403)), count(DISTINCT path) FILTER (WHERE status = 404) FROM control.requests WHERE at >= now() - interval '5 minutes' AND status IN (401, 403, 404) AND ip <> '' GROUP BY 1 HAVING count(*) >= 50", &[]).await? {
        let (ip, refused, paths): (String, i64, i64) = (r.get(0), r.get(1), r.get(2));
        if refused >= 50 { found.push(("credential_guessing", ip.clone(), "critical", format!("{ip} was refused {refused} times in five minutes"))); }
        if paths >= 30 { found.push(("scanning", ip.clone(), "warning", format!("{ip} tried {paths} addresses that do not exist"))); }
    }
    for (kind, about, severity, title) in &found {
        client.execute("INSERT INTO control.detections (kind, subject, severity, title) VALUES ($1, $2, $3, $4) ON CONFLICT (kind, subject) WHERE closed_at IS NULL DO UPDATE SET last_seen = now(), title = excluded.title", &[kind, about, severity, title]).await?;
    }
    client.execute("UPDATE control.detections SET closed_at = now() WHERE closed_at IS NULL AND last_seen < now() - interval '10 minutes'", &[]).await?;
    Ok(())
}
/// How many usual steps `value` is above the usual, and what is usual.
fn strange(value: f64, mut past: Vec<f64>, least: f64) -> (f64, f64) {
    let middle = |all: &mut Vec<f64>| { all.sort_by(f64::total_cmp); all.get(all.len() / 2).copied().unwrap_or(0.0) };
    let normal = middle(&mut past);
    let mut away: Vec<f64> = past.iter().map(|p| (p - normal).abs()).collect();
    let spread = 1.4826 * middle(&mut away);
    ((value - normal) / spread.max(least).max(normal * 0.1), normal)
}
