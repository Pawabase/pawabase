//! The request log: gathered in memory, written once a second. Beside each request it keeps counts, which stay exact when a flood is thinned out.

use std::{collections::HashMap, sync::{Arc, LazyLock, Mutex}, time::Duration};
use chrono::{DateTime, DurationRound, TimeDelta, Utc};
use deadpool_postgres::GenericClient;
use kernel::{App, crypto::sha256, trace};
use regex::Regex;
use serde_json::{Value, json};
use crate::numbers;

/// More than this in a second is counted but not kept line by line.
const MOST: usize = 5000;
/// And more than this is counted by the minute only.
const MOST_HELD: usize = 50_000;
/// So many names of one kind (addresses, routes) are told apart in a few seconds.
const MOST_NAMES: usize = 2000;
/// The upper ends of the groups answers are sorted into by how long they took, in microseconds; one more group is for the rest.
const BOUNDS: [i64; 13] = [1_000, 2_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 2_500_000, 5_000_000, 10_000_000];

pub struct Line {
    pub at: DateTime<Utc>, pub id: String, pub service: &'static str, pub method: String, pub path: String, pub status: u16, pub us: i32, pub ip: String, pub actor: Option<String>, pub user: Option<String>, pub agent: Option<String>, pub error: Option<String>,
    pub key: Option<String>, pub role: &'static str, pub country: Option<String>, pub bytes_in: i64, pub bytes_out: i64, pub spans: Vec<Value>,
}
#[derive(Default)] struct Held { lines: Vec<Line>, minutes: HashMap<DateTime<Utc>, (i64, i64, i64)> }
#[derive(Clone, Default)] struct Sum { n: i64, us: i64, bytes_in: i64, bytes_out: i64, lat: [i64; 14], e4: i64, e5: i64 }
impl Sum {
    fn add(&mut self, l: &Line) {
        self.n += 1;
        self.bytes_in += l.bytes_in;
        self.bytes_out += l.bytes_out;
        self.e4 += i64::from((400..500).contains(&l.status));
        self.e5 += i64::from(l.status >= 500);
        // a socket stays open: how long says nothing about the answer
        if l.status != 101 { self.us += i64::from(l.us); self.lat[BOUNDS.iter().position(|b| i64::from(l.us) <= *b).unwrap_or(13)] += 1; }
    }
}
type Dims = HashMap<(DateTime<Utc>, &'static str, String), Sum>;
#[derive(Default)] pub struct Log { held: Mutex<Held>, dims: Mutex<Dims> }

/// What Studio calls each part.
pub fn known_as(service: &str) -> &'static str { match service { "data" => "tablo", "auth" => "idhub", "files" => "storage_api", "functions" => "functions", "realtime" => "realtime", "mail" => "mail", _ => "control" } }

/// `/rest/v1/orders/42` is `/rest/v1/orders/:id`: one name for every call of a kind.
pub fn route_of(path: &str) -> String {
    let ident = |p: &str| {
        let b = p.as_bytes();
        !b.is_empty() && (b.iter().all(u8::is_ascii_digit) || b.len() >= 12 && b.iter().all(u8::is_ascii_hexdigit) || b.len() == 36 && b.iter().all(|c| c.is_ascii_hexdigit() || *c == b'-')
            || b.len() >= 16 && b.iter().any(u8::is_ascii_digit) && b.iter().all(|c| c.is_ascii_alphanumeric() || b"_-".contains(c)))
    };
    let file = |p: &str| p.rsplit_once('.').is_some_and(|(name, end)| !name.is_empty() && (1..=5).contains(&end.len()) && end.bytes().all(|b| b.is_ascii_alphanumeric()));
    let parts: Vec<String> = path.split('/').map(|p| if ident(p) { ":id".into() } else if file(p) { ":file".into() } else { p.chars().take(60).collect() }).collect();
    if parts.len() > 7 { format!("{}/…", parts[..7].join("/")) } else { parts.join("/") }
}
pub fn agent_of(agent: Option<&str>) -> &'static str {
    static KINDS: LazyLock<Vec<(&str, Regex)>> = LazyLock::new(|| [
        ("bot", "(?i)bot|crawl|spider|slurp|facebookexternalhit|scanner|nmap|sqlmap|nikto|zgrab|masscan"), ("pawabase sdk", "(?i)pawabase"), ("curl", "(?i)^curl|^wget"), ("python", "(?i)python|httpx|aiohttp"), ("node", "(?i)node|undici|axios|got "),
        ("go", "(?i)^go-http"), ("mobile app", "(?i)okhttp|dart|cfnetwork|expo"), ("postman", "(?i)postman|insomnia"), ("edge", "Edg/"), ("firefox", "Firefox/"), ("chrome", "Chrome/|CriOS/"), ("safari", "Safari/"),
    ].into_iter().filter_map(|(name, what)| Some((name, Regex::new(what).ok()?))).collect());
    match agent { None => "none", Some(a) => KINDS.iter().find(|(_, what)| what.is_match(a)).map_or("other", |(name, _)| name) }
}

impl Log {
    pub fn start(app: &Arc<App>) -> Arc<Self> {
        let log = Arc::new(Self::default());
        tokio::spawn({ let (log, app) = (log.clone(), app.clone()); async move {
            let mut beat = 0u64;
            loop { tokio::time::sleep(Duration::from_secs(1)).await; beat += 1; log.write_down(&app, beat % 5 == 0).await; }
        } });
        tokio::spawn({ let app = app.clone(); async move { loop { tokio::time::sleep(Duration::from_secs(300)).await; if let Err(error) = tidy(&app).await { tracing::warn!(%error, "the request log could not be tidied"); } } } });
        numbers::start(app);
        log
    }
    pub fn write(&self, line: Line) {
        let mut held = self.held.lock().unwrap_or_else(|e| e.into_inner());
        let minute = line.at.duration_trunc(TimeDelta::minutes(1)).unwrap_or(line.at);
        let m = held.minutes.entry(minute).or_default();
        *m = (m.0 + 1, m.1 + i64::from(line.status >= 500), m.2 + i64::from(line.us / 1000));
        if held.lines.len() < MOST_HELD { held.lines.push(line); }
    }
    /// Writes down what is held, all of it.
    pub async fn finish(&self, app: &App) { self.write_down(app, true).await; }
    /// When the database is away it is lost: the log must not fill the memory.
    async fn write_down(&self, app: &App, dims: bool) {
        let held = std::mem::take(&mut *self.held.lock().unwrap_or_else(|e| e.into_inner()));
        let (said, counts) = trace::take();
        if !held.lines.is_empty() { self.gather(&held.lines); }
        let dims = if dims { std::mem::take(&mut *self.dims.lock().unwrap_or_else(|e| e.into_inner())) } else { Dims::new() };
        if held.minutes.is_empty() && said.is_empty() && counts.is_empty() && dims.is_empty() { return; }
        let work = async {
            let client = app.db().await?;
            keep(&client, &held).await?;
            keep_dims(&client, dims).await?;
            keep_lines(&client, &said).await?;
            keep_errors(&client, &held.lines, &said).await?;
            let now = Utc::now();
            numbers::keep(&client, now, counts.into_iter().map(|((source, name), n)| (known_as(source).to_owned(), name.to_owned(), n)).collect()).await
        };
        if let Err(error) = work.await { eprintln!("requests could not be logged: {}", error.message); }
    }
    fn gather(&self, lines: &[Line]) {
        let mut dims = self.dims.lock().unwrap_or_else(|e| e.into_inner());
        for l in lines {
            let five = l.at.duration_trunc(TimeDelta::minutes(5)).unwrap_or(l.at);
            let named = [("route", Some(format!("{} {} {}", known_as(l.service), l.method, route_of(&l.path)))), ("ip", Some(l.ip.clone()).filter(|i| !i.is_empty())), ("key", l.key.clone()), ("country", l.country.clone()), ("status", Some(l.status.to_string())), ("agent", Some(agent_of(l.agent.as_deref()).into()))];
            let full = dims.len() > MOST_NAMES * 6;
            for (dim, name) in named {
                let Some(name) = name else { continue };
                let key = (five, dim, name);
                if full && !dims.contains_key(&key) { dims.entry((five, dim, "(other)".into())).or_default().add(l); } else { dims.entry(key).or_default().add(l); }
            }
        }
    }
}
macro_rules! all { ($l:expr, $f:expr) => { $l.iter().map($f).collect::<Vec<_>>() } }
async fn keep(client: &impl GenericClient, held: &Held) -> kernel::Result<()> {
    if held.minutes.is_empty() { return Ok(()); }
    let l = &held.lines[..held.lines.len().min(MOST)];
    // a busy second keeps the steps of what was slow or went wrong
    let steps = |l_: &&Line| -> Option<Value> { let l_ = *l_; if l_.spans.is_empty() || l.len() > 200 && l_.status < 500 && l_.us < 100_000 { None } else { Some(json!({"spans": l_.spans})) } };
    let refs: Vec<&Line> = l.iter().collect();
    let sql = client.prepare_cached("INSERT INTO control.requests (at, request, service, method, path, status, ms, ip, actor, agent, error, route, country, key_id, role, us, bytes_in, bytes_out, user_id, notes)
        SELECT * FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::text[], $5::text[], $6::int[], $7::int[], $8::text[], $9::text[], $10::text[], $11::text[], $12::text[], $13::text[], $14::text[], $15::text[], $16::int[], $17::bigint[], $18::bigint[], $19::text[], $20::jsonb[])").await?;
    client.execute(&sql, &[&all!(l, |l| l.at), &all!(l, |l| &l.id), &all!(l, |l| l.service), &all!(l, |l| &l.method), &all!(l, |l| &l.path), &all!(l, |l| i32::from(l.status)), &all!(l, |l| l.us / 1000), &all!(l, |l| &l.ip), &all!(l, |l| l.actor.as_deref()), &all!(l, |l| l.agent.as_deref()), &all!(l, |l| l.error.as_deref()),
        &all!(l, |l| route_of(&l.path)), &all!(l, |l| l.country.as_deref()), &all!(l, |l| l.key.as_deref()), &all!(l, |l| l.role), &all!(l, |l| l.us), &all!(l, |l| l.bytes_in), &all!(l, |l| l.bytes_out), &all!(l, |l| l.user.as_deref()), &refs.iter().map(steps).collect::<Vec<_>>()]).await?;
    for (minute, (count, errors, ms)) in &held.minutes {
        client.execute("INSERT INTO control.minutes AS m VALUES ($1, $2, $3, $4) ON CONFLICT (minute) DO UPDATE SET count = m.count + excluded.count, errors = m.errors + excluded.errors, ms = m.ms + excluded.ms", &[minute, count, errors, ms]).await?;
    }
    let mut sums: HashMap<(DateTime<Utc>, &str, i16), Sum> = HashMap::new();
    for l in &held.lines { sums.entry((l.at.duration_trunc(TimeDelta::minutes(1)).unwrap_or(l.at), known_as(l.service), (l.status / 100) as i16)).or_default().add(l); }
    for ((bucket, service, cls), s) in sums {
        let sql = client.prepare_cached("INSERT INTO control.sums AS x VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (bucket, service, cls) DO UPDATE SET n = x.n + excluded.n, dur_us = x.dur_us + excluded.dur_us, bytes_in = x.bytes_in + excluded.bytes_in, bytes_out = x.bytes_out + excluded.bytes_out, lat = control.plus(x.lat, excluded.lat)").await?;
        client.execute(&sql, &[&bucket, &service, &cls, &s.n, &s.us, &s.bytes_in, &s.bytes_out, &s.lat.to_vec()]).await?;
    }
    // how often each key was used, and when last
    let mut used: HashMap<&str, i64> = HashMap::new();
    for l in &held.lines { if let Some(key) = &l.key { *used.entry(key).or_default() += 1; } }
    if !used.is_empty() {
        let (ids, n): (Vec<&str>, Vec<i64>) = used.into_iter().unzip();
        client.execute("UPDATE pb.api_keys k SET use_count = use_count + u.n, last_used_at = now() FROM unnest($1::text[], $2::bigint[]) u(id, n) WHERE k.id = u.id", &[&ids, &n]).await?;
    }
    Ok(())
}
async fn keep_dims(client: &impl GenericClient, dims: Dims) -> kernel::Result<()> {
    if dims.is_empty() { return Ok(()); }
    let mut d: Vec<_> = dims.into_iter().collect();
    d.sort_by(|a, b| a.0.cmp(&b.0));
    let lat = all!(d, |(_, s)| json!(s.lat));
    let sql = client.prepare_cached("INSERT INTO control.dims AS x SELECT b, d, name, n, us, bi, bo, ARRAY(SELECT jsonb_array_elements_text(lat)::bigint), e4, e5 FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::bigint[], $5::bigint[], $6::bigint[], $7::bigint[], $8::jsonb[], $9::bigint[], $10::bigint[]) u(b, d, name, n, us, bi, bo, lat, e4, e5)
        ON CONFLICT (dim, bucket, name) DO UPDATE SET n = x.n + excluded.n, dur_us = x.dur_us + excluded.dur_us, bytes_in = x.bytes_in + excluded.bytes_in, bytes_out = x.bytes_out + excluded.bytes_out, lat = control.plus(x.lat, excluded.lat), e4 = x.e4 + excluded.e4, e5 = x.e5 + excluded.e5").await?;
    client.execute(&sql, &[&all!(d, |(k, _)| k.0), &all!(d, |(k, _)| k.1), &all!(d, |(k, _)| &k.2), &all!(d, |(_, s)| s.n), &all!(d, |(_, s)| s.us), &all!(d, |(_, s)| s.bytes_in), &all!(d, |(_, s)| s.bytes_out), &lat, &all!(d, |(_, s)| s.e4), &all!(d, |(_, s)| s.e5)]).await?;
    Ok(())
}
async fn keep_lines(client: &impl GenericClient, said: &[trace::Line]) -> kernel::Result<()> {
    if said.is_empty() { return Ok(()); }
    let sql = client.prepare_cached("INSERT INTO control.lines (ts, source, level, message, request_id, user_id, action, fields) SELECT * FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::text[], $8::jsonb[])").await?;
    client.execute(&sql, &[&all!(said, |s| s.ts), &all!(said, |s| part(&s.source)), &all!(said, |s| s.level), &all!(said, |s| &s.message), &all!(said, |s| s.request.as_deref()), &all!(said, |s| s.user.as_deref()), &all!(said, |s| s.action.as_deref()), &all!(said, |s| Some(&s.fields).filter(|f| !f.is_null()))]).await?;
    Ok(())
}
fn part(source: &str) -> &str { if matches!(source, "data" | "auth" | "files" | "functions" | "realtime" | "mail" | "control") { known_as(source) } else { source } }
/// Failures that are the same problem are one, with a count; one that was resolved opens again when it comes back.
async fn keep_errors(client: &impl GenericClient, lines: &[Line], said: &[trace::Line]) -> kernel::Result<()> {
    static VARYING: LazyLock<Option<Regex>> = LazyLock::new(|| Regex::new(r#"0x[0-9a-fA-F]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|\b\w*\d\w{11,}\b|\d+(\.\d+)?|'[^']*'|"[^"]*""#).ok());
    struct One { kind: &'static str, title: String, service: String, n: i64, first: DateTime<Utc>, last: DateTime<Utc>, sample: Value }
    let mut found: HashMap<String, One> = HashMap::new();
    let mut add = |print: String, kind, title: String, service: String, at, sample| { let one = found.entry(print).or_insert(One { kind, title, service, n: 0, first: at, last: at, sample }); one.n += 1; one.last = at; };
    for l in lines.iter().filter(|l| l.status >= 500) {
        let (service, route) = (known_as(l.service), route_of(&l.path));
        add(sha256(&format!("request {service} {} {route} {}", l.method, l.status)), "request", format!("{} {route} answered {}", l.method, l.status), service.into(), l.at, json!({"path": l.path, "status": l.status, "request_id": l.id, "duration_ms": f64::from(l.us) / 1000.0, "message": l.error}));
    }
    for s in said.iter().filter(|s| s.level == "error") {
        let title: String = s.message.lines().find(|l| !l.trim().is_empty()).unwrap_or("(empty)").trim().chars().take(200).collect();
        let same = VARYING.as_ref().map_or(title.clone(), |v| v.replace_all(&title, "?").into_owned());
        add(sha256(&format!("log {} {same}", s.source)), "log", title, part(&s.source).into(), s.ts, json!({"message": s.message.chars().take(4000).collect::<String>(), "request_id": s.request}));
    }
    for (print, e) in found {
        let id: i64 = client.query_one("INSERT INTO control.error_groups AS g (fingerprint, kind, title, service, n, first_seen, last_seen, sample) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (fingerprint) DO UPDATE SET n = g.n + excluded.n, last_seen = greatest(g.last_seen, excluded.last_seen), sample = excluded.sample, title = excluded.title,
              status = CASE WHEN g.status = 'resolved' AND excluded.last_seen > g.resolved_at THEN 'open' ELSE g.status END, regressed_at = CASE WHEN g.status = 'resolved' AND excluded.last_seen > g.resolved_at THEN now() ELSE g.regressed_at END RETURNING id",
            &[&print, &e.kind, &e.title, &e.service, &e.n, &e.first, &e.last, &e.sample]).await?.get(0);
        client.execute("INSERT INTO control.error_hours AS h VALUES ($1, date_trunc('hour', $2::timestamptz), $3) ON CONFLICT (group_id, bucket) DO UPDATE SET n = h.n + excluded.n", &[&id, &e.last, &e.n]).await?;
    }
    Ok(())
}
/// A week of requests and lines, and at most a million of each; the counts stay longer.
async fn tidy(app: &App) -> kernel::Result<()> {
    let client = app.db().await?;
    for sql in [
        "DELETE FROM control.requests WHERE at < now() - interval '7 days' OR id < (SELECT max(id) - 1000000 FROM control.requests)", "DELETE FROM control.lines WHERE ts < now() - interval '7 days' OR id < (SELECT max(id) - 1000000 FROM control.lines)",
        "DELETE FROM control.minutes WHERE minute < now() - interval '30 days'", "DELETE FROM control.sums WHERE bucket < now() - interval '90 days'", "DELETE FROM control.dims WHERE bucket < now() - interval '31 days'",
        "DELETE FROM control.metrics WHERE ts < now() - interval '7 days'", "DELETE FROM control.error_groups WHERE last_seen < now() - interval '30 days'", "DELETE FROM control.detections WHERE closed_at < now() - interval '30 days'",
    ] { client.execute(sql, &[]).await?; }
    Ok(())
}
