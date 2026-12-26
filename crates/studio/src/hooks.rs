//! Webhooks: what is sent to other services, and what they send here.

use kernel::{Error, Result, jobs::{Jobs, NewJob}};
use serde_json::{Value, json};
use crate::{Answer, Asked, S, asked, done, encode, jobs, nothing, number, text};

const OUT: &str = "jsonb_build_object('name', e.name, 'url', e.url, 'events', e.events, 'enabled', e.enabled, 'created_at', e.created_at, 'old_until', CASE WHEN e.old_until > now() THEN extract(epoch FROM e.old_until)::float8 END,
    'failing_since', extract(epoch FROM e.failing_since)::float8, 'off_reason', e.off_reason, 'headers', e.header_names, 'sent', d.n, 'failed', d.bad, 'retrying', d.again, 'last_at', d.last)";
const DAY: &str = "LEFT JOIN LATERAL (SELECT count(*) n, count(*) FILTER (WHERE j.state = 'failed') bad, count(*) FILTER (WHERE j.state = 'waiting' AND j.attempts > 0) again, max(j.created_at) last FROM pb.jobs j WHERE j.kind = 'webhook' AND j.target = e.id AND j.created_at >= now() - interval '24 hours') d ON true";
const IN: &str = "jsonb_build_object('name', s.name, 'kind', s.kind, 'options', jsonb_build_object('header', '', 'algorithm', 'sha256', 'encoding', 'hex', 'prefix', '', 'id_header', '') || s.options, 'function', s.function, 'enabled', s.enabled, 'created_at', s.created_at,
    'received', r.n, 'refused', r.bad, 'last_at', r.last, 'has_secret', s.sealed IS NOT NULL, 'url', $1::text || s.name)";
const DAY_IN: &str = "LEFT JOIN LATERAL (SELECT count(*) n, count(*) FILTER (WHERE r.refused IS NOT NULL) bad, max(r.at) last FROM fn.received r WHERE r.source = s.name AND r.at >= now() - interval '24 hours') r ON true";
const GOT: &str = "jsonb_build_object('id', r.id, 'source', r.source, 'type', nullif(r.type, ''), 'key', r.key, 'function', j.target, 'state', CASE j.state WHEN 'cancelled' THEN 'stopped' ELSE j.state END, 'refused', r.refused, 'at', r.at, 'attempts', coalesce(j.attempts, 0), 'error', j.error, 'status', j.result->'status', 'ms', j.duration_ms)";

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    if !s.app.settings.functions.on { return Err(Error::unavailable("Webhooks are turned off on this server.")); }
    match (method, p) {
        ("GET", ["webhooks"]) => Ok(json!({"data": s.rows(&format!("SELECT {OUT} FROM fn.endpoints e {DAY} ORDER BY e.name"), &[]).await?}).into()),
        ("POST", ["webhooks"]) => { let made = s.ask("POST", "/webhooks/v1/manage/outgoing", Some(body)).await?; Ok(Answer::With(http::StatusCode::CREATED, json!({"name": made["name"], "secret": made["secret"]}))) }
        ("GET", ["webhooks", name]) => Ok(out(s, name).await?.into()),
        ("PATCH" | "PUT", ["webhooks", name]) => { s.ask("PATCH", &format!("/webhooks/v1/manage/outgoing/{}", id(s, name).await?), Some(body)).await?; Ok(out(s, name).await?.into()) }
        ("DELETE", ["webhooks", name]) => { s.ask("DELETE", &format!("/webhooks/v1/manage/outgoing/{}", id(s, name).await?), None).await?; done() }
        ("POST", ["webhooks", name, "secret"]) => {
            let made = s.ask("POST", &format!("/webhooks/v1/manage/outgoing/{}/rotate", id(s, name).await?), None).await?;
            let until = made["old_until"].as_str().and_then(|t| t.parse::<chrono::DateTime<chrono::Utc>>().ok()).map(|t| t.timestamp());
            Ok(json!({"secret": made["secret"], "old_until": until}).into())
        }
        ("POST", ["webhooks", name, "test"]) => Ok(s.ask("POST", &format!("/webhooks/v1/manage/outgoing/{}/test", id(s, name).await?), None).await?.into()),
        (_, ["webhook-deliveries", rest @ ..]) => jobs::answer(s, "webhook", method, rest, q, body).await,

        ("GET", ["incoming-webhooks"]) => Ok(json!({"data": s.rows(&format!("SELECT {IN} FROM fn.sources s {DAY_IN} ORDER BY s.name"), &[&address(s)]).await?}).into()),
        ("POST", ["incoming-webhooks"]) => { s.ask("POST", "/webhooks/v1/manage/incoming", Some(tidy(body.clone()))).await?; Ok(Answer::With(http::StatusCode::CREATED, incoming(s, text(&body, "name")).await?)) }
        ("GET", ["incoming-webhooks", name]) => Ok(incoming(s, name).await?.into()),
        ("PATCH" | "PUT", ["incoming-webhooks", name]) => { s.ask("PATCH", &format!("/webhooks/v1/manage/incoming/{}", encode(name)), Some(tidy(body))).await?; Ok(incoming(s, name).await?.into()) }
        ("DELETE", ["incoming-webhooks", name]) => { s.ask("DELETE", &format!("/webhooks/v1/manage/incoming/{}", encode(name)), None).await?; done() }

        ("GET", ["received-webhooks"]) => {
            let result = asked(q, "result");
            let state = result.filter(|r| !matches!(*r, "kept" | "refused")).map(|r| if r == "stopped" { "cancelled" } else { r });
            Ok(json!({"data": s.rows(&format!("SELECT {GOT} FROM fn.received r LEFT JOIN pb.jobs j ON j.id = r.job WHERE ($1::text IS NULL OR r.source = $1) AND ($2::text IS NULL OR j.state = $2) AND ($3::text IS DISTINCT FROM 'refused' OR r.refused IS NOT NULL) AND ($3::text IS DISTINCT FROM 'kept' OR (r.refused IS NULL AND j.id IS NULL)) ORDER BY r.id DESC LIMIT $4"),
                &[&asked(q, "source").or(asked(q, "webhook")), &state, &result, &number(q, "limit", 100, 1, 1000)]).await?}).into())
        }
        ("GET", ["received-webhooks", "timeline"]) => {
            let (step, hours) = jobs::steps(q);
            Ok(json!({"step": step, "data": s.rows("SELECT jsonb_build_object('t', t, 'total', n, 'failed', bad) FROM (SELECT (floor(extract(epoch FROM r.at) / $1) * $1)::bigint t, count(*) n, count(*) FILTER (WHERE r.refused IS NOT NULL OR j.state = 'failed') bad FROM fn.received r LEFT JOIN pb.jobs j ON j.id = r.job
                WHERE r.at >= now() - make_interval(hours => $2) AND ($3::text IS NULL OR r.source = $3) GROUP BY 1) x ORDER BY t", &[&(step as f64), &hours, &asked(q, "source").or(asked(q, "webhook"))]).await?}).into())
        }
        ("POST", ["received-webhooks", "replay"]) => {
            let ids: Option<Vec<String>> = body["ids"].as_array().map(|all| all.iter().filter_map(|v| v.as_str().map(str::to_owned)).take(1000).collect());
            let hours = body["hours"].as_i64().unwrap_or(24).clamp(1, 24 * 30) as i32;
            let source = body["source"].as_str().or(body["target"].as_str()).filter(|v| !v.is_empty());
            let found = s.db().await?.query("SELECT r.id FROM fn.received r LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.refused IS NULL AND (j.id IS NULL OR j.state NOT IN ('waiting', 'running')) AND CASE WHEN $1::text[] IS NULL THEN j.state = 'failed' AND r.at >= now() - make_interval(hours => $2) ELSE r.id = ANY($1) END AND ($3::text IS NULL OR r.source = $3) ORDER BY r.id LIMIT 1000", &[&ids, &hours, &source]).await?;
            for row in &found { again(s, row.get(0), None).await?; }
            Ok(json!({"count": found.len()}).into())
        }
        ("GET", ["received-webhooks", id]) => {
            let row = s.db().await?.query_opt(&format!("SELECT {GOT} || jsonb_build_object('headers', r.headers, 'repeats', r.repeats), r.body FROM fn.received r LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.id = $1"), &[id]).await?.ok_or_else(|| Error::not_found("There is no such message. Only the latest are kept."))?;
            let (mut found, raw): (Value, Vec<u8>) = (row.get(0), row.get(1));
            found["data"] = serde_json::from_slice(&raw).unwrap_or_else(|_| String::from_utf8_lossy(&raw).into_owned().into());
            found["runs"] = jobs::of_received(s, id).await?.into();
            Ok(found.into())
        }
        ("POST", ["received-webhooks", id, "again"]) => { let made = again(s, id, body.get("data")).await?; s.audit("received.replayed", id, json!({"as": made})).await?; Ok(json!({"id": made}).into()) }
        _ => Err(nothing()),
    }
}
async fn id(s: &S, name: &str) -> Result<String> { Ok(s.db().await?.query_opt("SELECT id FROM fn.endpoints WHERE name = $1 OR id = $1", &[&name]).await?.ok_or_else(|| Error::not_found("There is no such webhook."))?.get(0)) }
async fn out(s: &S, name: &str) -> Result<Value> { s.row(&format!("SELECT {OUT} FROM fn.endpoints e {DAY} WHERE e.name = $1"), &[&name]).await?.ok_or_else(|| Error::not_found("There is no such webhook.")) }
async fn incoming(s: &S, name: &str) -> Result<Value> { s.row(&format!("SELECT {IN} FROM fn.sources s {DAY_IN} WHERE s.name = $2"), &[&address(s), &name]).await?.ok_or_else(|| Error::not_found("There is no such webhook.")) }
fn address(s: &S) -> String { format!("{}/webhooks/v1/", s.url()) }
/// An empty secret means it is left as it is.
fn tidy(mut body: Value) -> Value { if let Some(b) = body.as_object_mut() && b.get("secret").is_some_and(|v| v.as_str() == Some("")) { b.remove("secret"); } body }

async fn again(s: &S, id: &str, data: Option<&Value>) -> Result<Option<String>> {
    let client = s.db().await?;
    let row = client.query_opt("SELECT r.source, s.function, r.refused, j.state IN ('waiting', 'running'), r.key, r.type, r.at, r.job FROM fn.received r JOIN fn.sources s ON s.name = r.source LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.id = $1", &[&id]).await?.ok_or_else(|| Error::not_found("There is no such message."))?;
    if row.get::<_, Option<String>>(2).is_some() { return Err(Error::conflict("It was refused, so it is not run.")); }
    if row.get::<_, Option<bool>>(3) == Some(true) { return Err(Error::conflict("It is still waiting or running.")); }
    let source: String = row.get(0);
    let function = row.get::<_, Option<String>>(1).ok_or_else(|| Error::conflict("Choose a function for this webhook first."))?;
    // with other data it is given as an event of its own; without, the bytes as they came
    let payload = match data { Some(data) => json!({"received": id, "event": {"id": kernel::id(), "type": row.get::<_, String>(5), "time": row.get::<_, chrono::DateTime<chrono::Utc>>(6), "source": source, "data": data}}), None => json!({"received": id}) };
    let made = Jobs::enqueue(&client, &NewJob { started_by: format!("webhook:{source}"), ..NewJob::new("function", function, payload) }).await?;
    client.execute("UPDATE pb.jobs SET again_of = $2, by_hand = true WHERE id = $1", &[&made, &row.get::<_, Option<String>>(7)]).await?;
    client.execute("UPDATE fn.received SET job = $2 WHERE id = $1", &[&id, &made]).await?;
    s.app.jobs.wake();
    Ok(made)
}
