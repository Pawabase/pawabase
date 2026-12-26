//! What Traffic, Logs and Analytics ask: counts, lists of requests and lines, slow statements, errors and how the machine does.

use std::{collections::{BTreeMap, HashMap}, sync::LazyLock};
use chrono::{DateTime, TimeDelta, Utc};
use kernel::{Error, Result};
use regex::Regex;
use serde_json::{Map, Value, json};
use tokio_postgres::{Row, types::ToSql};
use crate::{Asked, S, asked, nothing, number};

const BOUNDS: [i64; 13] = [1_000, 2_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 2_500_000, 5_000_000, 10_000_000];
type Values = Vec<Box<dyn ToSql + Sync + Send>>;
fn refs(values: &Values) -> Vec<&(dyn ToSql + Sync)> { values.iter().map(|v| &**v as &(dyn ToSql + Sync)).collect() }
fn said(t: i64) -> String { DateTime::from_timestamp(t, 0).unwrap_or_default().to_rfc3339() }
fn slot(column: &str, step: i64) -> String { format!("(floor(extract(epoch FROM {column}) / {step}) * {step})::bigint") }

#[derive(Clone, Default)] struct Sum { n: i64, us: i64, bytes_in: i64, bytes_out: i64, e4: i64, e5: i64, lat: Vec<i64> }
/// The columns of one, in the order it reads them.
const SUMS: &str = "sum(n)::bigint, sum(dur_us)::bigint, sum(bytes_in)::bigint, sum(bytes_out)::bigint, ARRAY[sum(lat[1]), sum(lat[2]), sum(lat[3]), sum(lat[4]), sum(lat[5]), sum(lat[6]), sum(lat[7]), sum(lat[8]), sum(lat[9]), sum(lat[10]), sum(lat[11]), sum(lat[12]), sum(lat[13]), sum(lat[14])]::bigint[]";
impl Sum {
    fn read(r: &Row, at: usize) -> Self { Self { n: r.get(at), us: r.get(at + 1), bytes_in: r.get(at + 2), bytes_out: r.get(at + 3), lat: r.get(at + 4), e4: 0, e5: 0 } }
    fn of(r: &Row, at: usize, cls: i16) -> Self { let s = Self::read(r, at); Self { e4: if cls == 4 { s.n } else { 0 }, e5: if cls == 5 { s.n } else { 0 }, ..s } }
    fn add(&mut self, o: &Self) {
        for (a, b) in [(&mut self.n, o.n), (&mut self.us, o.us), (&mut self.bytes_in, o.bytes_in), (&mut self.bytes_out, o.bytes_out), (&mut self.e4, o.e4), (&mut self.e5, o.e5)] { *a += b; }
        self.lat.resize(14, 0);
        for (a, b) in self.lat.iter_mut().zip(&o.lat) { *a += b; }
    }
    /// How long the slowest of `q` of them took, guessed inside the group it is in.
    fn percentile(&self, q: f64) -> f64 {
        let total: i64 = self.lat.iter().sum();
        if total == 0 { return 0.0; }
        let (target, mut seen, mut low) = (q * total as f64, 0.0, 0.0);
        for (i, count) in self.lat.iter().enumerate() {
            let (high, count) = (BOUNDS.get(i).map_or(20_000_000.0, |b| *b as f64), *count as f64);
            if count > 0.0 && seen + count >= target { return (low + (high - low) * ((target - seen) / count)) / 1000.0; }
            seen += count;
            low = high;
        }
        10_000.0
    }
    fn view(&self) -> Map<String, Value> {
        let timed: i64 = self.lat.iter().sum();
        let Value::Object(view) = json!({"requests": self.n, "server_errors": self.e5, "client_errors": self.e4, "error_rate": if self.n > 0 { self.e5 as f64 / self.n as f64 } else { 0.0 }, "avg_ms": if timed > 0 { self.us as f64 / timed as f64 / 1000.0 } else { 0.0 },
            "p50_ms": self.percentile(0.5), "p95_ms": self.percentile(0.95), "p99_ms": self.percentile(0.99), "bytes_in": self.bytes_in, "bytes_out": self.bytes_out}) else { return Map::new() };
        view
    }
    fn at(&self, t: i64) -> Value { let mut v = self.view(); v.insert("t".into(), said(t).into()); Value::Object(v) }
}

pub async fn read(s: &S, path: &str, q: &Asked) -> Result<Value> {
    let minutes = number(q, "minutes", 60, 1, 90 * 1440);
    let service = asked(q, "service");
    match path {
        "overview" => overview(s, minutes, service, asked(q, "each") == Some("1")).await,
        "breakdown" => breakdown(s, minutes, asked(q, "by").unwrap_or("route"), asked(q, "order").unwrap_or("requests"), number(q, "limit", 25, 1, 300), service).await,
        "breakdown/routes" => routes(s, minutes, service.ok_or_else(|| Error::invalid("Say which service."))?, number(q, "limit", 200, 1, 300)).await,
        "breakdown/one" => one(s, minutes, asked(q, "by").unwrap_or("route"), asked(q, "name").unwrap_or("")).await,
        "stream" => stream(s, q, None).await,
        "requests" => stream(s, q, Some("request")).await,
        "logs" => stream(s, q, Some("log")).await,
        "stream/volume" => volume(s, q).await,
        "trace" => trace(s, asked(q, "id").unwrap_or("")).await,
        "errors" => errors(s, q).await,
        "usage" => Ok(json!({"data": s.rows("SELECT jsonb_build_object('day', day::date, 'requests', n, 'errors', e, 'bytes_in', i, 'bytes_out', o) FROM (SELECT date_trunc('day', bucket) AS day, sum(n) n, coalesce(sum(n) FILTER (WHERE cls = 5), 0) e, sum(bytes_in) i, sum(bytes_out) o FROM control.sums WHERE bucket >= date_trunc('day', now()) - make_interval(days => $1::int) GROUP BY 1) x ORDER BY day", &[&(number(q, "days", 30, 1, 90) as i32)]).await?})),
        "compute" => compute(s, minutes).await,
        "slow-queries" => slow(s, minutes, number(q, "over", 100, 1, 600_000) as f64, number(q, "limit", 50, 1, 300), service).await,
        "metrics" => match asked(q, "name") {
            None => Ok(json!({"data": s.rows("SELECT jsonb_build_object('name', name, 'sources', array_agg(DISTINCT source)) FROM control.metrics WHERE ts >= now() - interval '1 day' GROUP BY name ORDER BY name", &[]).await?})),
            Some(name) => metric(s, minutes, name, service).await,
        },
        _ => Err(nothing()),
    }
}

async fn overview(s: &S, minutes: i64, service: Option<&str>, each: bool) -> Result<Value> {
    let step = match minutes { ..=180 => 60, ..=1440 => 300, ..=10_080 => 3600, _ => 21_600 };
    let now = Utc::now();
    let (since, before) = (now - TimeDelta::minutes(minutes), now - TimeDelta::minutes(2 * minutes));
    let client = s.db().await?;
    let rows = client.query(&format!("SELECT {}, service, cls, {SUMS} FROM control.sums WHERE bucket >= $1 AND ($2::text IS NULL OR service = $2) GROUP BY 1, 2, 3", slot("bucket", step)), &[&since, &service]).await?;
    let past = client.query(&format!("SELECT cls, {SUMS} FROM control.sums WHERE bucket >= $1 AND bucket < $2 AND ($3::text IS NULL OR service = $3) GROUP BY 1"), &[&before, &since, &service]).await?;
    drop(client);
    let noticed = s.rows("SELECT jsonb_build_object('id', id, 'kind', kind, 'title', title, 'severity', severity, 'opened_at', opened_at, 'closed_at', closed_at) FROM control.detections WHERE closed_at IS NULL OR closed_at >= $1 ORDER BY opened_at DESC LIMIT 20", &[&since]).await?;
    let (mut totals, mut was, mut points, mut services, mut classes) = (Sum::default(), Sum::default(), HashMap::<i64, Sum>::new(), HashMap::<String, (Sum, HashMap<i64, Sum>)>::new(), BTreeMap::<String, i64>::new());
    for r in &rows {
        let (t, name, cls): (i64, String, i16) = (r.get(0), r.get(1), r.get(2));
        let sum = Sum::of(r, 3, cls);
        totals.add(&sum);
        points.entry(t).or_default().add(&sum);
        *classes.entry(format!("{cls}xx")).or_default() += sum.n;
        let of = services.entry(name).or_default();
        of.0.add(&sum);
        of.1.entry(t).or_default().add(&sum);
    }
    for r in &past { was.add(&Sum::of(r, 1, r.get(0))); }
    let stamps: Vec<i64> = (since.timestamp() / step * step..=now.timestamp()).step_by(step as usize).collect();
    let empty = Sum::default();
    let line = |of: &HashMap<i64, Sum>| stamps.iter().map(|t| of.get(t).unwrap_or(&empty).at(*t)).collect::<Vec<_>>();
    let mut services: Vec<_> = services.into_iter().collect();
    services.sort_by_key(|(_, (sum, _))| -sum.n);
    let (now_, was) = (totals.view(), was.view());
    // how far each moved, as a part of what it was; nothing when there was nothing before
    let change: Map<String, Value> = now_.iter().map(|(k, v)| { let (n, b) = (v.as_f64().unwrap_or(0.0), was[k].as_f64().unwrap_or(0.0)); (k.clone(), if b == 0.0 { Value::Null } else { json!((n - b) / b) }) }).collect();
    Ok(json!({"window_minutes": minutes, "step_seconds": step, "totals": now_, "previous": was, "change": change, "series": line(&points), "by_status": classes, "detections": noticed,
        "by_service": services.iter().map(|(name, (sum, over))| { let mut v = sum.view(); v.insert("service".into(), json!(name)); if each { v.insert("series".into(), json!(line(over))); } v }).collect::<Vec<_>>()}))
}
fn dimension(by: &str) -> Result<&str> { if ["route", "ip", "key", "country", "status", "agent"].contains(&by) { Ok(by) } else { Err(Error::invalid("by is route, ip, key, country, status or agent.")) } }
async fn breakdown(s: &S, minutes: i64, by: &str, order: &str, limit: i64, service: Option<&str>) -> Result<Value> {
    dimension(by)?;
    let order = match order { "requests" => "3", "errors" => "2", "client_errors" => "8", "bandwidth" => "6", "slowest" => "9", "time" => "4", _ => return Err(Error::invalid("order is requests, errors, client_errors, bandwidth, slowest or time.")) };
    let since = Utc::now() - TimeDelta::minutes(minutes + 5);
    // a route's name starts with the part that answers it
    let of = service.map(|n| format!("{n} ")).unwrap_or_default();
    let client = s.db().await?;
    let rows = client.query(&format!("SELECT name, sum(e5)::bigint, {SUMS}, sum(e4)::bigint, (sum(dur_us) / greatest(sum(n), 1))::bigint FROM control.dims WHERE dim = $1 AND bucket >= $2 AND starts_with(name, $3) GROUP BY 1 ORDER BY {order} DESC, 1 LIMIT $4"), &[&by, &since, &of, &limit]).await?;
    let total: i64 = client.query_one("SELECT coalesce(sum(n), 0)::bigint FROM control.dims WHERE dim = $1 AND bucket >= $2 AND starts_with(name, $3)", &[&by, &since, &of]).await?.get(0);
    // a key is known by its name
    let names: HashMap<String, String> = if by == "key" { client.query("SELECT id, name FROM pb.api_keys", &[]).await?.iter().map(|r| (r.get(0), r.get(1))).collect() } else { HashMap::new() };
    Ok(json!({"data": rows.iter().map(|r| {
        let sum = Sum { e5: r.get(1), e4: r.get(7), ..Sum::read(r, 2) };
        let mut v = sum.view();
        v.remove("requests");
        let (errors, name) = (v.remove("server_errors"), r.get::<_, String>(0));
        v.extend([("name".into(), json!(name)), ("label".into(), json!(names.get(&name))), ("n".into(), json!(sum.n)), ("errors".into(), json!(errors)), ("share".into(), json!(if total > 0 { sum.n as f64 / total as f64 } else { 0.0 }))]);
        v
    }).collect::<Vec<_>>()}))
}
async fn routes(s: &S, minutes: i64, service: &str, limit: i64) -> Result<Value> {
    let step = match minutes { ..=180 => 300, ..=1440 => 1800, ..=10_080 => 21_600, _ => 43_200 };
    let now = Utc::now().timestamp();
    let first = (now - minutes * 60) / step * step;
    let stamps: Vec<i64> = (first..=now).step_by(step as usize).collect();
    let rows = s.db().await?.query(&format!("SELECT name, {}, sum(n)::bigint, sum(e4)::bigint, sum(e5)::bigint, sum(bytes_in)::bigint, sum(bytes_out)::bigint FROM control.dims WHERE dim = 'route' AND bucket >= to_timestamp($1::float8) AND starts_with(name, $2) GROUP BY 1, 2", slot("bucket", step)), &[&(first as f64), &format!("{service} ")]).await?;
    let mut all: BTreeMap<String, [Vec<i64>; 5]> = BTreeMap::new();
    for r in &rows {
        let at = ((r.get::<_, i64>(1) - first) / step) as usize;
        if at >= stamps.len() { continue; }
        let one = all.entry(r.get(0)).or_insert_with(|| std::array::from_fn(|_| vec![0; stamps.len()]));
        for (i, column) in one.iter_mut().enumerate() { column[at] = r.get(i + 2); }
    }
    let mut routes: Vec<_> = all.into_iter().collect();
    routes.sort_by_key(|(_, c)| -c[0].iter().sum::<i64>());
    routes.truncate(limit as usize);
    Ok(json!({"window_minutes": minutes, "step_seconds": step, "times": stamps.iter().map(|t| said(*t)).collect::<Vec<_>>(), "routes": routes.iter().map(|(name, [n, refused, failed, bytes_in, bytes_out])| json!({"name": name, "n": n, "refused": refused, "failed": failed, "bytes_in": bytes_in, "bytes_out": bytes_out})).collect::<Vec<_>>()}))
}
async fn one(s: &S, minutes: i64, by: &str, name: &str) -> Result<Value> {
    dimension(by)?;
    let step = match minutes { ..=1440 => 300, ..=10_080 => 3600, _ => 21_600 };
    let rows = s.db().await?.query(&format!("SELECT {}, {SUMS}, sum(e4)::bigint, sum(e5)::bigint FROM control.dims WHERE dim = $1 AND name = $2 AND bucket >= $3 GROUP BY 1 ORDER BY 1", slot("bucket", step)), &[&by, &name, &(Utc::now() - TimeDelta::minutes(minutes + 5))]).await?;
    let sums: Vec<(i64, Sum)> = rows.iter().map(|r| (r.get(0), Sum { e4: r.get(6), e5: r.get(7), ..Sum::read(r, 1) })).collect();
    let mut all = Sum::default();
    for (_, sum) in &sums { all.add(sum); }
    Ok(json!({"name": name, "totals": all.view(), "series": sums.iter().map(|(t, sum)| sum.at(*t)).collect::<Vec<_>>()}))
}

// ---- searching: words and `field:value`

/// The requests as Studio knows them.
const REQUESTS: &str = "(SELECT id, at AS ts, request AS request_id, CASE service WHEN 'data' THEN 'tablo' WHEN 'auth' THEN 'idhub' WHEN 'files' THEN 'storage_api' WHEN 'functions' THEN 'functions' WHEN 'realtime' THEN 'realtime' WHEN 'mail' THEN 'mail' ELSE 'control' END AS service,
  method, path, route, status, us AS duration_us, ip, country, key_id, role, user_id, actor, agent AS ua, error, bytes_in, bytes_out, notes FROM control.requests)";
const OF_REQUESTS: [(&str, &str); 20] = [("path", "path"), ("route", "route"), ("method", "method"), ("status", "status"), ("service", "service"), ("source", "service"), ("ip", "ip"), ("country", "country"), ("key", "key_id"), ("key_id", "key_id"), ("role", "role"), ("user", "user_id"), ("agent", "ua"), ("ua", "ua"),
    ("request_id", "request_id"), ("request", "request_id"), ("duration", "duration_us"), ("error", "error"), ("in", "bytes_in"), ("out", "bytes_out")];
const OF_LINES: [(&str, &str); 10] = [("source", "source"), ("service", "source"), ("level", "level"), ("message", "message"), ("request_id", "request_id"), ("request", "request_id"), ("user", "user_id"), ("role", "role"), ("action", "action"), ("function", "fields->>'function'")];
static TERM: LazyLock<Option<Regex>> = LazyLock::new(|| Regex::new(r#"(-?)(?:([a-z_]+):)?(?:"([^"]*)"|(\S+))"#).ok());
static COMPARE: LazyLock<Option<Regex>> = LazyLock::new(|| Regex::new(r"^(>=|<=|>|<)?(-?\d+(?:\.\d+)?)$").ok());
struct Term { not: bool, name: Option<String>, value: String }
fn terms(text: &str) -> Vec<Term> {
    TERM.as_ref().map(|t| t.captures_iter(text).map(|c| Term { not: &c[1] == "-", name: c.get(2).map(|m| m.as_str().to_owned()), value: c.get(3).or(c.get(4)).map(|m| m.as_str().to_owned()).unwrap_or_default() }).filter(|t| !t.value.is_empty()).collect()).unwrap_or_default()
}
fn like(text: &str) -> String { text.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_").replace('*', "%") }
fn clauses(terms: &[&Term], fields: &[(&str, &str)], free: &str, with: &mut Values) -> Result<Vec<String>> {
    let mut all = Vec::new();
    for t in terms {
        let column = match &t.name { None => free, Some(n) => fields.iter().find(|(f, _)| f == n).map(|(_, c)| *c).ok_or_else(|| Error::invalid(format!("There is no field called {n}.")))? };
        let mut arg = |v: Box<dyn ToSql + Sync + Send>| { with.push(v); format!("${}", with.len()) };
        let v = t.value.as_str();
        let upper = matches!(column, "method" | "country");
        let shape = |v: &str| if upper { v.to_uppercase() } else if column == "level" { v.to_lowercase() } else { v.to_owned() };
        let clause = if matches!(column, "status" | "duration_us" | "bytes_in" | "bytes_out") {
            if column == "status" && v.len() == 3 && v.ends_with("xx") && v.as_bytes()[0].is_ascii_digit() { let low = i32::from(v.as_bytes()[0] - b'0') * 100; format!("status BETWEEN {low} AND {}", low + 99) }
            else {
                let found = COMPARE.as_ref().and_then(|c| c.captures(v)).ok_or_else(|| Error::invalid(format!("{0} needs a number, such as {0}:>500.", t.name.as_deref().unwrap_or_default())))?;
                let n = found[2].parse::<f64>().unwrap_or(0.0) * if column == "duration_us" { 1000.0 } else { 1.0 };
                format!("{column} {} {}::float8", found.get(1).map_or("=", |m| m.as_str()), arg(Box::new(n)))
            }
        }
        else if column == "user_id" && matches!(v.to_lowercase().as_str(), "none" | "anonymous") { "user_id IS NULL".into() }
        else if column == "user_id" && fields.len() > 10 { let a = arg(Box::new(v.to_owned())); format!("(user_id = {a} OR actor = {a})") }
        else if matches!(column, "path" | "ua" | "message" | "error") { format!("{column} ILIKE {}", arg(Box::new(format!("%{}%", like(v))))) }
        else if v.contains(',') && !v.contains('*') { format!("{column} = ANY({}::text[])", arg(Box::new(v.split(',').map(|p| shape(p.trim())).filter(|p| !p.is_empty()).collect::<Vec<_>>()))) }
        else if v.contains('*') { format!("{column} ILIKE {}", arg(Box::new(like(v)))) }
        else { format!("{column} = {}::text", arg(Box::new(shape(v)))) };
        all.push(if t.not { format!("NOT coalesce({clause}, false)") } else { clause });
    }
    Ok(all)
}
const LEVELS: [(&str, &str, &str); 3] = [("error", "status >= 500", "level IN ('error', 'critical', 'fatal')"), ("warning", "status BETWEEN 400 AND 499", "level IN ('warning', 'warn')"), ("info", "status < 400", "level NOT IN ('error', 'critical', 'fatal', 'warning', 'warn')")];
/// The part of a search that is about requests, and the part about lines: `(is about requests, from, where, values)`.
fn about(text: &str, since: DateTime<Utc>, until: DateTime<Utc>, only: Option<&str>) -> Result<Vec<(bool, String, Values)>> {
    let (mut kind, mut level, mut show, mut rest) = (only.map(str::to_owned), None, Vec::new(), Vec::new());
    let all = terms(text);
    for t in &all {
        match t.name.as_deref() {
            Some("type") if !t.not => kind = Some(t.value.to_lowercase()), Some("level") if !t.not => level = Some(t.value.to_lowercase()),
            Some("show") if !t.not => show = t.value.split(',').filter(|w| !w.is_empty()).map(str::to_owned).collect::<Vec<_>>(),
            _ => rest.push(t),
        }
    }
    if kind.as_deref().is_some_and(|k| !["request", "log", "action"].contains(&k)) { return Err(Error::invalid("type is request, action or log.")); }
    let level = match level { None => None, Some(l) => Some(LEVELS.iter().find(|(n, _, _)| *n == l).ok_or_else(|| Error::invalid("level is error, warning or info."))?) };
    let names: Vec<&str> = rest.iter().filter_map(|t| t.name.as_deref()).collect();
    if let Some(bad) = names.iter().find(|n| !OF_REQUESTS.iter().any(|(f, _)| f == *n) && !OF_LINES.iter().any(|(f, _)| f == *n)) { return Err(Error::invalid(format!("There is no field called {bad}."))); }
    let mut found = Vec::new();
    for requests in [true, false] {
        let fields: &[(&str, &str)] = if requests { &OF_REQUESTS } else { &OF_LINES };
        if !names.iter().all(|n| fields.iter().any(|(f, _)| f == n)) { continue; }
        if match kind.as_deref() { None => false, Some("request") => !requests, _ => requests } { continue; }
        let sources: Vec<String> = show.iter().filter(|w| *w != "request").cloned().collect();
        // a search only one of them can answer looks there even when it is not shown
        let hidden = !show.is_empty() && if requests { !show.iter().any(|w| w == "request") } else { sources.is_empty() };
        let sole = names.iter().any(|n| !(if requests { &OF_LINES[..] } else { &OF_REQUESTS[..] }).iter().any(|(f, _)| f == n));
        if hidden && !sole { continue; }
        let mut with: Values = vec![Box::new(since), Box::new(until)];
        let mut wheres = vec!["ts >= $1".to_owned(), "ts < $2".into()];
        if let Some((_, of_request, of_line)) = level { wheres.push((*if requests { of_request } else { of_line }).into()); }
        if !requests { match kind.as_deref() { Some("log") if only.is_none() => wheres.push("action IS NULL".into()), Some("action") => wheres.push("action IS NOT NULL".into()), _ => {} } }
        if !requests && !sources.is_empty() && !hidden { with.push(Box::new(sources)); wheres.push(format!("source = ANY(${}::text[])", with.len())); }
        wheres.extend(clauses(&rest, fields, if requests { "path" } else { "message" }, &mut with)?);
        found.push((requests, wheres.join(" AND "), with));
    }
    Ok(found)
}
fn window(q: &Asked) -> Result<(DateTime<Utc>, DateTime<Utc>)> {
    let time = |name: &str| asked(q, name).map(|v| v.parse::<DateTime<Utc>>().map_err(|_| Error::invalid(format!("{name} is a time such as 2026-01-31T12:00:00Z.")))).transpose();
    let until = time("until")?.unwrap_or_else(|| Utc::now() + TimeDelta::minutes(1));
    Ok((time("since")?.unwrap_or_else(|| until - TimeDelta::minutes(number(q, "minutes", 1440, 1, 90 * 1440))), until))
}
const SHOWN: &str = "jsonb_build_object('id', id, 'kind', 'request', 'ts', ts, 'source', service, 'service', service, 'level', CASE WHEN status >= 500 THEN 'error' WHEN status >= 400 THEN 'warning' ELSE 'info' END, 'request_id', request_id, 'method', method, 'path', path, 'route', route, 'status', status,
  'duration_us', duration_us, 'duration_ms', round(duration_us / 1000.0, 2), 'origin_ms', NULL, 'ip', ip, 'country', country, 'key_id', key_id, 'role', role, 'user_id', user_id, 'actor', actor, 'ua', ua, 'error', error, 'bytes_in', bytes_in, 'bytes_out', bytes_out)";
const LINE: &str = "jsonb_build_object('id', id, 'kind', CASE WHEN action IS NULL THEN 'log' ELSE 'action' END, 'ts', ts, 'source', source, 'level', level, 'message', message, 'request_id', request_id, 'user_id', user_id, 'role', role, 'action', action, 'fields', fields)";
async fn stream(s: &S, q: &Asked, only: Option<&str>) -> Result<Value> {
    let (since, until) = window(q)?;
    let limit = number(q, "limit", 100, 1, 500);
    let bad = || Error::invalid("before is not a place this list gave out.");
    let before = asked(q, "before").map(|b| -> Result<(DateTime<Utc>, i32, i64)> { let mut p = b.split('|'); let mut next = || p.next().ok_or_else(bad); Ok((next()?.parse().map_err(|_| bad())?, next()?.parse().map_err(|_| bad())?, next()?.parse().map_err(|_| bad())?)) }).transpose()?;
    let mut found: Vec<((DateTime<Utc>, i32, i64), Value)> = Vec::new();
    for (requests, mut wheres, mut with) in about(asked(q, "q").unwrap_or(""), since, until, only)? {
        let (rank, table, shown) = if requests { (1, REQUESTS, SHOWN) } else { (0, "control.lines", LINE) };
        if let Some((ts, r, id)) = before {
            let n = with.len();
            with.extend([Box::new(ts) as Box<dyn ToSql + Sync + Send>, Box::new(r), Box::new(id)]);
            wheres += &format!(" AND ts <= ${0} AND (ts, {rank}, id) < (${0}::timestamptz, ${1}::int, ${2}::bigint)", n + 1, n + 2, n + 3);
        }
        for r in s.db().await?.query(&format!("SELECT ts, id, {shown} FROM {table} x WHERE {wheres} ORDER BY ts DESC, id DESC LIMIT {}", limit + 1), &refs(&with)).await? { found.push(((r.get(0), rank, r.get(1)), r.get(2))); }
    }
    found.sort_by(|a, b| b.0.cmp(&a.0));
    let more = found.len() as i64 > limit;
    found.truncate(limit as usize);
    let next = found.last().filter(|_| more).map(|((ts, rank, id), _)| format!("{}|{rank}|{id}", ts.to_rfc3339_opts(chrono::SecondsFormat::Micros, true)));
    Ok(json!({"data": found.into_iter().map(|(_, v)| v).collect::<Vec<_>>(), "next": next}))
}
async fn volume(s: &S, q: &Asked) -> Result<Value> {
    let (since, until) = window(q)?;
    let span = (until - since).num_seconds();
    let step = [10, 30, 60, 300, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200, 86_400].into_iter().find(|step| span / step <= 62).unwrap_or(86_400);
    let mut points: BTreeMap<i64, [i64; 3]> = (since.timestamp() / step * step..until.timestamp()).step_by(step as usize).map(|t| (t, [0; 3])).collect();
    for (requests, wheres, with) in about(asked(q, "q").unwrap_or(""), since, until, None)? {
        let counts: Vec<String> = ["info", "warning", "error"].iter().filter_map(|n| LEVELS.iter().find(|(l, _, _)| l == n)).map(|(_, r, l)| format!("count(*) FILTER (WHERE {})", if requests { r } else { l })).collect();
        for r in s.db().await?.query(&format!("SELECT {}, {} FROM {} x WHERE {wheres} GROUP BY 1", slot("ts", step), counts.join(", "), if requests { REQUESTS } else { "control.lines" }), &refs(&with)).await? {
            if let Some(p) = points.get_mut(&r.get::<_, i64>(0)) { for (i, n) in p.iter_mut().enumerate() { *n += r.get::<_, i64>(i + 1); } }
        }
    }
    Ok(json!({"step_seconds": step, "total": points.values().flatten().sum::<i64>(), "series": points.iter().map(|(t, [info, warning, error])| json!({"t": said(*t), "info": info, "warning": warning, "error": error})).collect::<Vec<_>>()}))
}
async fn trace(s: &S, id: &str) -> Result<Value> {
    let requests = s.rows(&format!("SELECT {SHOWN} FROM {REQUESTS} x WHERE request_id = $1 LIMIT 20"), &[&id]).await?;
    let services = s.rows(&format!("SELECT jsonb_build_object('ts', ts - duration_us * interval '1 microsecond', 'service', service, 'status', status, 'duration_ms', duration_us / 1000.0, 'data', jsonb_build_object('method', method, 'path', path, 'route', route, 'role', role, 'user', coalesce(actor, user_id), 'error', error, 'bytes_in', bytes_in, 'bytes_out', bytes_out, 'notes', coalesce(notes, '{{}}'))) FROM {REQUESTS} x WHERE request_id = $1 LIMIT 20"), &[&id]).await?;
    let lines = s.rows("SELECT jsonb_build_object('ts', ts, 'source', source, 'level', level, 'message', message, 'fields', fields) FROM control.lines WHERE request_id = $1 ORDER BY ts, id LIMIT 500", &[&id]).await?;
    if requests.is_empty() && lines.is_empty() { return Err(Error::not_found("Nothing is kept about that request. It may be older than a week.")); }
    Ok(json!({"request_id": id, "requests": requests, "services": services, "logs": lines}))
}
async fn errors(s: &S, q: &Asked) -> Result<Value> {
    let (since, _) = window(q)?;
    Ok(json!({"data": s.rows("SELECT to_jsonb(g) - 'fingerprint' || jsonb_build_object('recent', coalesce(h.n, 0), 'series', coalesce(h.series, '[]')) FROM control.error_groups g LEFT JOIN LATERAL (SELECT sum(n) AS n, jsonb_agg(jsonb_build_object('t', bucket, 'n', n) ORDER BY bucket) AS series FROM control.error_hours WHERE group_id = g.id AND bucket >= date_trunc('hour', $2::timestamptz)) h ON true
        WHERE ($1 = 'all' OR g.status = $1) AND g.last_seen >= $2 ORDER BY g.last_seen DESC LIMIT $3", &[&asked(q, "status").unwrap_or("open"), &since, &number(q, "limit", 100, 1, 300)]).await?}))
}
pub async fn change(s: &S, path: &str, body: &Value) -> Result<Value> {
    let id: i64 = path.strip_prefix("errors/").and_then(|id| id.parse().ok()).ok_or_else(nothing)?;
    let status = body["status"].as_str().filter(|w| ["open", "resolved", "ignored"].contains(w)).ok_or_else(|| Error::invalid("status is open, resolved or ignored."))?;
    if s.db().await?.execute("UPDATE control.error_groups SET status = $2, resolved_at = CASE WHEN $2 = 'resolved' THEN now() END WHERE id = $1", &[&id, &status]).await? == 0 { return Err(Error::not_found("That error is not here any more.")); }
    Ok(json!({"ok": true}))
}

fn step_for(minutes: i64) -> i64 { match minutes { ..=180 => 60, ..=1440 => 300, _ => 3600 } }
async fn compute(s: &S, minutes: i64) -> Result<Value> {
    let step = step_for(minutes);
    let rows = s.db().await?.query(&format!("SELECT source, name, {}, avg(value), max(value) FROM control.metrics WHERE ts >= $1 AND name = ANY($2::text[]) GROUP BY 1, 2, 3 ORDER BY 3", slot("ts", step)), &[&(Utc::now() - TimeDelta::minutes(minutes)), &vec!["cpu_percent", "memory_mb", "memory_limit_mb", "threads", "open_files", "up"]]).await?;
    let mut all: BTreeMap<String, BTreeMap<String, Vec<(i64, f64, f64)>>> = BTreeMap::new();
    for r in &rows { all.entry(r.get(0)).or_default().entry(r.get(1)).or_default().push((r.get(2), r.get(3), r.get(4))); }
    let ages: HashMap<String, f64> = s.db().await?.query("SELECT source, extract(epoch FROM now() - max(ts))::float8 FROM control.metrics WHERE name = 'up' AND ts >= now() - interval '1 day' GROUP BY 1", &[]).await?.iter().map(|r| (r.get(0), r.get(1))).collect();
    Ok(json!({"window_minutes": minutes, "step_seconds": step, "services": all.iter().map(|(name, series)| json!({
        "service": name, "latest": series.iter().filter_map(|(k, v)| Some((k.clone(), v.last()?.1))).collect::<BTreeMap<_, _>>(), "peak": series.iter().map(|(k, v)| (k.clone(), v.iter().map(|p| p.2).fold(0.0, f64::max))).collect::<BTreeMap<_, _>>(),
        "series": series.iter().map(|(k, v)| (k.clone(), v.iter().map(|(t, avg, max)| json!({"t": said(*t), "avg": avg, "max": max})).collect::<Vec<_>>())).collect::<BTreeMap<_, _>>(), "seconds_since_seen": ages.get(name), "reporting": ages.get(name).is_some_and(|a| *a < 150.0),
    })).collect::<Vec<_>>()}))
}
async fn metric(s: &S, minutes: i64, name: &str, source: Option<&str>) -> Result<Value> {
    let step = step_for(minutes);
    let rows = s.db().await?.query(&format!("SELECT source, {}, avg(value), max(value), sum(value) FROM control.metrics WHERE name = $1 AND ts >= $2 AND ($3::text IS NULL OR source = $3) GROUP BY 1, 2 ORDER BY 2", slot("ts", step)), &[&name, &(Utc::now() - TimeDelta::minutes(minutes)), &source]).await?;
    let mut lines: BTreeMap<String, Vec<(i64, f64, f64, f64)>> = BTreeMap::new();
    for r in &rows { lines.entry(r.get(0)).or_default().push((r.get(1), r.get(2), r.get(3), r.get(4))); }
    Ok(json!({"name": name, "step_seconds": step, "lines": lines.iter().map(|(source, p)| json!({"source": source, "points": p.iter().map(|(t, avg, max, sum)| json!({"t": said(*t), "avg": avg, "max": max, "sum": sum})).collect::<Vec<_>>(), "mean": p.iter().map(|p| p.1).sum::<f64>() / p.len().max(1) as f64})).collect::<Vec<_>>()}))
}
async fn slow(s: &S, minutes: i64, over: f64, limit: i64, service: Option<&str>) -> Result<Value> {
    let since = Utc::now() - TimeDelta::minutes(minutes);
    let at = slot("ts", step_for(minutes));
    let took = "(fields->>'duration_ms')::float8";
    let data = s.rows(&format!("SELECT jsonb_build_object('sql', message, 'service', source, 'calls', count(*), 'avg_ms', avg({took}), 'max_ms', max({took}), 'p95_ms', percentile_cont(0.95) WITHIN GROUP (ORDER BY {took}), 'total_ms', sum({took}), 'rows', avg((fields->>'rows')::float8), 'failed', count(*) FILTER (WHERE level = 'error'), 'last', max(ts), 'slowest_request', (array_agg(request_id ORDER BY {took} DESC))[1])
        FROM control.lines WHERE action = 'db.query' AND ts >= $1 AND ($3::text IS NULL OR source = $3) GROUP BY message, source HAVING max({took}) >= $2 ORDER BY max({took}) DESC LIMIT $4"), &[&since, &over, &service, &limit]).await?;
    let client = s.db().await?;
    let mut spans: BTreeMap<i64, (f64, f64, i64)> = BTreeMap::new();
    for r in client.query(&format!("SELECT {at}, coalesce(sum(value) FILTER (WHERE name = 'db_queries'), 0), coalesce(sum(value) FILTER (WHERE name = 'db_query_ms'), 0) FROM control.metrics WHERE ts >= $1 AND name IN ('db_queries', 'db_query_ms') AND ($2::text IS NULL OR source = $2) GROUP BY 1"), &[&since, &service]).await? { let e = spans.entry(r.get(0)).or_default(); e.0 = r.get(1); e.1 = r.get(2); }
    for r in client.query(&format!("SELECT {at}, count(*) FROM control.lines WHERE action = 'db.query' AND ts >= $1 AND {took} >= $2 AND ($3::text IS NULL OR source = $3) GROUP BY 1"), &[&since, &over, &service]).await? { spans.entry(r.get(0)).or_default().2 = r.get(1); }
    let (calls, ms) = spans.values().fold((0.0, 0.0), |a, s| (a.0 + s.0, a.1 + s.1));
    Ok(json!({"window_minutes": minutes, "over_ms": over, "total_queries": calls as i64, "avg_ms": if calls > 0.0 { ms / calls } else { 0.0 }, "data": data,
        "series": spans.iter().map(|(t, (n, ms, slow))| json!({"t": said(*t), "calls": *n as i64, "slow": slow, "avg_ms": if *n > 0.0 { ms / n } else { 0.0 }})).collect::<Vec<_>>()}))
}
