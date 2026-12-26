//! Functions, what starts them, their values and the events they hear.

use chrono::{DateTime, Utc};
use kernel::{Error, Result, events::Events, jobs::{Jobs, NewJob}};
use serde_json::{Map, Value, json};
use crate::{Answer, Asked, S, asked, done, encode, jobs, nothing, number, text};

const STARTER: &str = r#"export default async (request, { env, user }) => {
  const { name = "world" } = request.method === "POST" ? await request.json() : {};
  console.log("Saying hello to", name);

  return Response.json({ message: `Hello, ${name}` });
};
"#;
/// Studio says who may call a function with a word and a list of roles; the server with one or the other.
const ACCESS: &str = "'access', CASE WHEN jsonb_typeof(f.access) = 'array' THEN 'user' WHEN f.access = '\"signed_in\"' THEN 'user' ELSE f.access #>> '{}' END, 'roles', CASE WHEN jsonb_typeof(f.access) = 'array' THEN f.access ELSE '[]' END";
const LIST: &str = "jsonb_build_object('name', f.name, 'version', f.version, 'created_at', f.created_at, 'deployed_at', v.created_at, 'calls', c.n, 'failures', c.bad, 'ms', c.ms, 'last_run', c.last,
    'events', (SELECT count(*) FROM fn.triggers t WHERE t.function = f.name AND t.kind = 'event'), 'schedules', (SELECT count(*) FROM fn.triggers t WHERE t.function = f.name AND t.kind = 'schedule'), 'webhooks', (SELECT count(*) FROM fn.sources s WHERE s.function = f.name),";
/// Calls someone waited for, and the tries of those nobody did.
const RUNS: &str = "(SELECT c.id, c.function, c.at, c.method, c.path, c.status, c.failed, c.ms, 'call' AS started_by, NULL::text AS job_id, c.logs, c.error FROM fn.calls c
    UNION ALL SELECT 't' || t.id, j.target, t.at, 'POST', '/', t.status, t.error IS NOT NULL, t.ms, j.started_by, j.id, t.logs, t.error FROM fn.tries t JOIN pb.jobs j ON j.id = t.job AND j.kind = 'function')";
const TRIGGER: &str = "jsonb_build_object('id', t.id, 'function', t.function, 'kind', t.kind, 'event', t.event, 'cron', t.cron, 'every', t.every, 'timezone', t.timezone, 'data', coalesce(t.data, '{}'), 'enabled', t.enabled,
    'next_at', CASE WHEN t.enabled THEN extract(epoch FROM t.next_at)::float8 END, 'last_at', extract(epoch FROM t.last_at)::float8, 'created_at', t.created_at)";
const EVENT: &str = "jsonb_build_object('n', e.seq, 'id', e.id, 'type', e.type, 'source', CASE WHEN e.type LIKE 'files.%' THEN 'files' WHEN e.type LIKE 'user.%' OR e.type LIKE 'org.%' THEN 'auth' ELSE 'data' END, 'actor', e.actor,
    'subject', coalesce(e.data->'record'->>'id', e.data->>'id', e.data->>'name'), 'at', e.created_at, 'data', e.data, 'started', (SELECT count(*) FROM pb.jobs j WHERE j.event_id = e.id), 'note', NULL)";

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    if !s.app.settings.functions.on { return Err(Error::unavailable("Functions are turned off on this server.")); }
    match (method, p) {
        ("GET", ["functions"]) => {
            // a week, as the history is kept
            let data = s.rows(&format!("SELECT {LIST} {ACCESS}) FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = f.version LEFT JOIN LATERAL (SELECT count(*) n, count(*) FILTER (WHERE r.failed) bad, percentile_cont(0.5) WITHIN GROUP (ORDER BY r.ms) ms, max(r.at) last
                FROM {RUNS} r WHERE r.function = f.name AND r.at >= now() - interval '24 hours') c ON true ORDER BY f.name"), &[]).await?;
            Ok(json!({"data": data, "ready": true}).into())
        }
        ("POST", ["functions"]) => {
            let mut new = change(&body)?;
            new.insert("name".into(), body["name"].clone());
            if !new.contains_key("source") { new.insert("source".into(), STARTER.into()); }
            s.ask("POST", "/functions/v1/manage/functions", Some(new.into())).await?;
            Ok(Answer::With(http::StatusCode::CREATED, one(s, text(&body, "name")).await?))
        }
        ("GET", ["functions", name]) => Ok(one(s, name).await?.into()),
        ("PATCH", ["functions", name]) => { s.ask("PATCH", &at(name, ""), Some(change(&body)?.into())).await?; Ok(one(s, name).await?.into()) }
        ("DELETE", ["functions", name]) => { s.ask("DELETE", &at(name, ""), None).await?; done() }
        ("POST", ["functions", name, "try"]) => {
            let mut sent = body.clone();
            // Studio's own credential is not the project's
            if let Some(headers) = sent.get_mut("headers").and_then(Value::as_object_mut) { headers.retain(|k, _| !matches!(k.to_ascii_lowercase().as_str(), "apikey" | "authorization" | "host")); }
            let mut got = s.ask("POST", &at(name, "/try"), Some(sent)).await?;
            let mut logs = pairs(&got["logs"]);
            if let Some(error) = got["error"].as_str().filter(|e| !logs.iter().any(|l| l[1].as_str().is_some_and(|m| m.contains(*e)))) { logs.push(json!(["error", error])); }
            got["logs"] = logs.into();
            Ok(got.into())
        }
        ("GET", ["functions", name, "versions"]) => Ok(json!({"data": s.rows("SELECT jsonb_build_object('version', v.version, 'at', v.created_at, 'by', v.created_by, 'packages', v.packages, 'size', length(v.code), 'back_to', nullif(substring(v.note FROM '^Back to version ([0-9]+)$'), '')::int) FROM fn.versions v WHERE v.function = $1 ORDER BY v.version DESC", &[name]).await?}).into()),
        ("GET", ["functions", name, "versions", v]) => { let got = s.get(&at(name, &format!("/versions/{}", encode(v)))).await?; Ok(json!({"version": got["version"], "source": got["source"], "packages": got["packages"], "at": got["created_at"]}).into()) }
        ("POST", ["functions", name, "versions", v, "restore"]) => { s.ask("POST", &at(name, &format!("/versions/{}/restore", encode(v))), None).await?; Ok(one(s, name).await?.into()) }
        ("GET", ["functions", name, "runs"]) => {
            let failed = asked(q, "result").map(|r| r == "failed");
            let rows = s.rows(&format!("SELECT jsonb_build_object('id', r.id, 'at', r.at, 'method', r.method, 'path', r.path, 'status', r.status, 'failed', r.failed, 'ms', r.ms, 'started_by', r.started_by, 'job_id', r.job_id, 'logs', r.logs, 'error', r.error) FROM {RUNS} r
                WHERE r.function = $1 AND ($2::bool IS NULL OR r.failed = $2) ORDER BY r.at DESC LIMIT $3"), &[name, &failed, &number(q, "limit", 100, 1, 500)]).await?;
            Ok(json!({"data": rows.into_iter().map(|mut r| {
                let mut logs = pairs(&r["logs"]);
                if let Some(error) = r["error"].as_str().filter(|e| !logs.iter().any(|l| l[1].as_str().is_some_and(|m| m.contains(*e)))) { logs.push(json!(["error", error])); }
                r["logs"] = logs.into();
                r
            }).collect::<Vec<_>>()}).into())
        }
        ("GET", ["functions", name, "timeline"]) => {
            let (step, hours) = jobs::steps(q);
            let data = s.rows(&format!("SELECT jsonb_build_object('t', t, 'total', n, 'failed', bad) FROM (SELECT (floor(extract(epoch FROM r.at) / $1::float8) * $1::float8)::bigint t, count(*) n, count(*) FILTER (WHERE r.failed) bad FROM {RUNS} r WHERE r.function = $2 AND r.at >= now() - make_interval(hours => $3) GROUP BY 1) x ORDER BY t"), &[&(step as f64), name, &hours]).await?;
            let row = s.db().await?.query_one(&format!("SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY r.ms), percentile_cont(0.95) WITHIN GROUP (ORDER BY r.ms) FROM {RUNS} r WHERE r.function = $1 AND r.at >= now() - make_interval(hours => $2)"), &[name, &hours]).await?;
            Ok(json!({"step": step, "data": data, "middle": row.get::<_, Option<f64>>(0), "slow": row.get::<_, Option<f64>>(1)}).into())
        }
        ("POST", ["functions", name, "triggers"]) => { let made = s.ask("POST", &at(name, "/triggers"), Some(body)).await?; Ok(Answer::With(http::StatusCode::CREATED, trigger(s, text(&made, "id")).await?)) }

        ("GET", ["triggers"]) => Ok(json!({"data": s.rows(&format!("SELECT {TRIGGER} FROM fn.triggers t WHERE $1::text IS NULL OR t.function = $1 ORDER BY t.id"), &[&asked(q, "function")]).await?}).into()),
        (_, ["triggers", id]) => {
            let found = trigger(s, id).await?;
            let path = at(text(&found, "function"), &format!("/triggers/{}", encode(id)));
            match method {
                "GET" => Ok(found.into()),
                "PATCH" => { s.ask("PATCH", &path, Some(body)).await?; Ok(trigger(s, id).await?.into()) }
                "DELETE" => { s.ask("DELETE", &path, None).await?; done() }
                _ => Err(nothing()),
            }
        }
        ("POST", ["triggers", id, "run"]) => {
            let found = trigger(s, id).await?;
            if found["kind"] != "schedule" { return Err(Error::conflict("Only a schedule can be run by hand. Send its event instead.")); }
            let data = body.get("data").cloned().unwrap_or_else(|| found["data"].clone());
            let client = s.db().await?;
            let job = Jobs::enqueue(&client, &NewJob { started_by: "schedule".into(), ..NewJob::new("function", text(&found, "function"), json!({"data": data, "schedule": id})) }).await?;
            client.execute("UPDATE pb.jobs SET by_hand = true WHERE id = $1", &[&job]).await?;
            s.app.jobs.wake();
            s.audit("trigger.run", text(&found, "function"), json!({"id": id})).await?;
            Ok(json!({"id": job}).into())
        }

        (_, ["function-jobs", rest @ ..]) => jobs::answer(s, "function", method, rest, q, body).await,

        ("GET", ["function-events"]) => {
            let started = asked(q, "started").map(|v| v == "yes");
            Ok(json!({"data": s.rows(&format!("SELECT {EVENT} FROM pb.events e WHERE ($1::text IS NULL OR e.type = $1) AND ($2::bool IS NULL OR EXISTS (SELECT 1 FROM pb.jobs j WHERE j.event_id = e.id) = $2) AND ($3::bigint IS NULL OR e.seq < $3) ORDER BY e.seq DESC LIMIT $4"),
                &[&asked(q, "type"), &started, &asked(q, "before").and_then(|v| v.parse::<i64>().ok()), &number(q, "limit", 100, 1, 1000)]).await?}).into())
        }
        ("POST", ["function-events"]) => {
            let kind = text(&body, "type").trim();
            if kind.is_empty() || kind.len() > 200 || !kind.contains('.') || !kind.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b)) { return Err(Error::invalid("An event's name is words with dots between, such as order.paid.")); }
            let data = body.get("data").filter(|d| !d.is_null()).cloned().unwrap_or_else(|| json!({}));
            let id = Events::emit(&s.db().await?, kind, &data, s.ctx.actor(), 0).await?;
            s.app.events.wake();
            Ok(Answer::With(http::StatusCode::CREATED, json!({"id": id, "type": kind})))
        }
        ("GET", ["function-events", id]) => {
            let mut found = s.row(&format!("SELECT {EVENT} FROM pb.events e WHERE e.id = $1 OR e.seq::text = $1"), &[id]).await?.ok_or_else(|| Error::not_found("There is no such event. Only the latest are kept."))?;
            found["work"] = s.rows("SELECT jsonb_build_object('id', j.id, 'kind', j.kind, 'target', coalesce(e.name, j.target), 'state', CASE j.state WHEN 'cancelled' THEN 'stopped' ELSE j.state END, 'error', j.error, 'attempts', j.attempts) FROM pb.jobs j LEFT JOIN fn.endpoints e ON j.kind = 'webhook' AND e.id = j.target WHERE j.event_id = $1 ORDER BY j.id LIMIT 200", &[&text(&found, "id")]).await?.into();
            Ok(found.into())
        }

        ("GET", ["function-values"]) => Ok(json!({"data": s.rows("SELECT jsonb_build_object('name', name, 'updated_at', updated_at) FROM fn.env ORDER BY name", &[]).await?}).into()),
        ("PUT", ["function-values", name]) => { s.ask("PUT", "/functions/v1/manage/values", Some(Value::Object(Map::from_iter([((*name).to_owned(), body["value"].as_str().unwrap_or_default().into())])))).await?; done() }
        ("DELETE", ["function-values", name]) => { s.ask("DELETE", &format!("/functions/v1/manage/values/{}", encode(name)), None).await?; done() }
        _ => Err(nothing()),
    }
}
fn at(name: &str, rest: &str) -> String { format!("/functions/v1/manage/functions/{}{rest}", encode(name)) }
/// What a function logged, as `[level, text]`.
pub fn pairs(logs: &Value) -> Vec<Value> { logs.as_array().map(|all| all.iter().map(|l| json!([l["level"].as_str().unwrap_or("log"), l["message"].as_str().unwrap_or_default()])).collect()).unwrap_or_default() }

async fn one(s: &S, name: &str) -> Result<Value> {
    s.row(&format!("SELECT jsonb_build_object('name', f.name, 'source', v.source, 'version', f.version, 'created_at', f.created_at, 'deployed_at', v.created_at, 'packages', v.packages, 'admin', f.admin, 'sql', f.sql, {ACCESS}) FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = f.version WHERE f.name = $1"), &[&name]).await?
        .ok_or_else(|| Error::not_found(format!("There is no function called \"{name}\".")))
}
fn change(body: &Value) -> Result<Map<String, Value>> {
    let mut out = Map::new();
    for name in ["source", "packages", "admin", "sql"] { if let Some(v) = body.get(name).filter(|v| !v.is_null()) { out.insert(name.into(), v.clone()); } }
    let roles = body["roles"].as_array().filter(|r| !r.is_empty());
    match (body["access"].as_str(), roles) {
        (Some("user") | None, Some(roles)) => { out.insert("access".into(), json!(roles)); }
        (Some("user"), None) => { out.insert("access".into(), "signed_in".into()); }
        (None, None) if body["roles"].is_array() => { out.insert("access".into(), "signed_in".into()); }
        (Some(word @ ("key" | "public")), _) => { out.insert("access".into(), word.into()); }
        (None, None) => {}
        _ => return Err(Error::invalid("A function can be called with a key, by people who signed in, or by anyone.")),
    }
    Ok(out)
}
async fn trigger(s: &S, id: &str) -> Result<Value> {
    let mut found = s.row(&format!("SELECT {TRIGGER} FROM fn.triggers t WHERE t.id = $1"), &[&id]).await?.ok_or_else(|| Error::not_found("There is no such trigger."))?;
    let mut upcoming = Vec::new();
    if found["kind"] == "schedule" && let Some(at) = found["next_at"].as_f64() {
        let mut next: Option<DateTime<Utc>> = DateTime::from_timestamp(at as i64, 0);
        while let Some(time) = next && upcoming.len() < 5 {
            upcoming.push(time.timestamp());
            next = functions::next_time(found["cron"].as_str(), found["every"].as_i64().map(|n| n as i32), text(&found, "timezone"), Some(time), time).ok();
        }
    }
    found["upcoming"] = json!(upcoming);
    Ok(found)
}
