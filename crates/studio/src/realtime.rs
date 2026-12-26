//! Channels: their rules, and who is on them now.

use kernel::{Error, Result};
use serde_json::{Value, json};
use crate::{Answer, Asked, S, encode, done, nothing, text};

const RULES: &str = "/realtime/v1/manage/channels";
/// A rule as Studio knows it. Presence is on or off there; the server asks a policy, or `false`.
fn shown(rule: &Value, kept: Option<&Value>) -> Value {
    let word = |name: &str| rule[name].as_str().unwrap_or_default();
    let mut out = json!({"id": word("pattern"), "pattern": word("pattern"), "kind": "public", "subscribe": rule["subscribe"], "publish": policy(&rule["publish"]), "presence": rule["presence"] != false, "history": rule["keep"], "retention_seconds": rule["keep_seconds"],
        "message_size_limit": rule["max_bytes"], "publish_rate_limit": rule["rate"], "subscription_limit": rule["most"], "description": rule["description"], "created_at": rule["created_at"], "updated_at": rule["updated_at"]});
    if let Some(kind) = kept.and_then(|k| k["kind"].as_str()) { out["kind"] = kind.into(); }
    out
}
/// `false` is Studio's "deny".
fn policy(p: &Value) -> Value { if *p == false { "deny".into() } else { p.clone() } }
fn back(p: &Value) -> Value { if *p == "deny" { false.into() } else { p.clone() } }

pub async fn rules(s: &S, method: &str, p: &[&str], body: Value) -> Result<Answer> {
    match (method, &p[1..]) {
        ("GET", []) => {
            let kinds = s.kept("channel").await?;
            Ok(json!({"data": s.all(RULES).await?.iter().map(|r| shown(r, kinds.iter().find(|k| k["name"] == r["pattern"]))).collect::<Vec<_>>()}).into())
        }
        ("GET", [pattern]) => Ok(one(s, pattern).await?.into()),
        ("POST", []) => {
            let pattern = text(&body, "pattern").trim();
            if s.all(RULES).await?.iter().any(|r| r["pattern"] == pattern) { return Err(Error::conflict(format!("There is a rule for \"{pattern}\" already.")).code("already_exists")); }
            save(s, pattern, &body).await
        }
        ("PATCH" | "PUT", [pattern]) => {
            let mut now = one(s, pattern).await?;
            if let (Some(now), Some(new)) = (now.as_object_mut(), body.as_object()) { for (k, v) in new { now.insert(k.clone(), v.clone()); } }
            save(s, pattern, &now).await
        }
        ("DELETE", [pattern]) => { s.ask("DELETE", &format!("{RULES}/{}", encode(pattern)), None).await?; s.forget("channel", pattern).await?; done() }
        _ => Err(nothing()),
    }
}
async fn one(s: &S, pattern: &str) -> Result<Value> {
    let kept = s.kept_one("channel", pattern).await?;
    s.all(RULES).await?.iter().find(|r| r["pattern"] == *pattern).map(|r| shown(r, kept.as_ref())).ok_or_else(|| Error::not_found("There is no such rule."))
}
async fn save(s: &S, pattern: &str, rule: &Value) -> Result<Answer> {
    let number = |name: &str| rule[name].as_i64().unwrap_or(0).max(0);
    let keep = number("retention_seconds");
    let subscribe = back(&rule["subscribe"]);
    let sent = json!({"subscribe": if subscribe.is_null() { "authenticated".into() } else { subscribe }, "publish": if rule["publish"].is_null() { "authenticated".into() } else { back(&rule["publish"]) }, "presence": if rule["presence"] == false { json!(false) } else { Value::Null },
        "keep": number("history"), "keep_seconds": if keep == 0 { Value::Null } else { json!(keep) }, "description": text(rule, "description"), "most": number("subscription_limit"), "rate": number("publish_rate_limit"), "max_bytes": number("message_size_limit")});
    s.ask("PUT", &format!("{RULES}/{}", encode(pattern)), Some(sent)).await?;
    s.keep("channel", pattern, &json!({"kind": rule["kind"].as_str().unwrap_or("public")})).await?;
    Ok(one(s, pattern).await?.into())
}

pub async fn live(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    let at = |rest: &str| format!("/realtime/v1/manage/{rest}");
    match (method, p) {
        ("GET", ["summary"]) => {
            let mut now = s.get(&at("stats")).await?;
            now["published"] = now["messages"].take();
            now["denied"] = now["refused"].clone();
            now["live_query_updates"] = now["live_updates"].take();
            now["counters"] = json!({"published": now["published"], "delivered": now["delivered"], "live_query_updates": now["live_query_updates"], "dropped": now["dropped"], "denied": now["denied"], "failed": 0});
            Ok(now.into())
        }
        ("GET", ["connections"]) => Ok(s.get(&at("connections")).await?.into()),
        ("DELETE", ["connections", id]) => { s.ask("DELETE", &at(&format!("connections/{}", encode(id))), None).await?; done() }
        ("GET", ["channels"]) => Ok(s.get(&at("live")).await?.into()),
        ("GET", ["channels", name]) => {
            let mut found = s.get(&at(&format!("live/{}?limit={}", encode(name), crate::number(q, "limit", 100, 1, 1000)))).await?;
            let configured = found["rule"]["configured"].clone();
            found["rule"] = shown(&found["rule"], s.kept_one("channel", text(&found["rule"], "pattern")).await?.as_ref());
            found["rule"]["configured"] = configured;
            Ok(found.into())
        }
        ("DELETE", ["channels", name, "subscribers"]) => { s.ask("DELETE", &at(&format!("live/{}/subscribers", encode(name))), None).await?; done() }
        ("DELETE", ["channels", name, "subscribers", id]) => { s.ask("DELETE", &at(&format!("live/{}/subscribers/{}", encode(name), encode(id))), None).await?; done() }
        ("GET", ["activity"]) => Ok(s.get(&at("activity")).await?.into()),
        ("POST", ["publish"]) => Ok(s.ask("POST", "/realtime/v1/publish", Some(body)).await?.into()),
        _ => Err(nothing()),
    }
}
