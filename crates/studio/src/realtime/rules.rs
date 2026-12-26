//! The rules of channels: who may listen and who may speak, and how much is kept.
//!
//! The realtime part keeps the rules, in its own words; Studio's differ a little, and whether a channel is called public or private is only Studio's.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done, nothing};
use crate::client::Studio;
use crate::request::{encode, text};

/// Where the realtime part keeps them.
const RULES: &str = "/realtime/v1/manage/channels";

/// A rule as Studio knows it. Presence is on or off there; the server asks a policy, or `false`.
pub fn shown(rule: &Value, kept: Option<&Value>) -> Value {
    let word = |name: &str| rule[name].as_str().unwrap_or_default();
    let mut out = json!({
        "id": word("pattern"),
        "pattern": word("pattern"),
        "kind": "public",
        "subscribe": rule["subscribe"],
        "publish": policy(&rule["publish"]),
        "presence": rule["presence"] != false,
        "history": rule["keep"],
        "retention_seconds": rule["keep_seconds"],
        "message_size_limit": rule["max_bytes"],
        "publish_rate_limit": rule["rate"],
        "subscription_limit": rule["most"],
        "description": rule["description"],
        "created_at": rule["created_at"],
        "updated_at": rule["updated_at"]
    });
    if let Some(kind) = kept.and_then(|k| k["kind"].as_str()) {
        out["kind"] = kind.into();
    }
    out
}

/// `false` is Studio's "deny".
fn policy(rule: &Value) -> Value {
    if *rule == false {
        "deny".into()
    } else {
        rule.clone()
    }
}
/// Studio's "deny" as the server has it.
fn back(word: &Value) -> Value {
    if *word == "deny" {
        false.into()
    } else {
        word.clone()
    }
}

/// `/studio/api/platform/realtime-channels…`.
pub async fn rules(studio: &Studio, method: &str, parts: &[&str], body: Value) -> Result<Answer> {
    match (method, &parts[1..]) {
        ("GET", []) => {
            let kinds = studio.kept("channel").await?;
            Ok(json!({
                "data": studio
                    .all(RULES)
                    .await?
                    .iter()
                    .map(|r| shown(r, kinds.iter().find(|k| k["name"] == r["pattern"])))
                    .collect::<Vec<_>>()
            })
            .into())
        }
        ("GET", [pattern]) => Ok(one(studio, pattern).await?.into()),
        ("POST", []) => {
            let pattern = text(&body, "pattern").trim();
            if studio
                .all(RULES)
                .await?
                .iter()
                .any(|r| r["pattern"] == pattern)
            {
                return Err(
                    Error::conflict(format!("There is a rule for \"{pattern}\" already."))
                        .code("already_exists"),
                );
            }
            save(studio, pattern, &body).await
        }
        ("PATCH" | "PUT", [pattern]) => {
            let mut now = one(studio, pattern).await?;
            if let (Some(now), Some(new)) = (now.as_object_mut(), body.as_object()) {
                for (k, v) in new {
                    now.insert(k.clone(), v.clone());
                }
            }
            save(studio, pattern, &now).await
        }
        ("DELETE", [pattern]) => {
            studio
                .ask("DELETE", &format!("{RULES}/{}", encode(pattern)), None)
                .await?;
            studio.forget("channel", pattern).await?;
            done()
        }
        _ => Err(nothing()),
    }
}

/// One rule, by the pattern it is for.
async fn one(studio: &Studio, pattern: &str) -> Result<Value> {
    let kept = studio.kept_one("channel", pattern).await?;
    studio
        .all(RULES)
        .await?
        .iter()
        .find(|r| r["pattern"] == *pattern)
        .map(|r| shown(r, kept.as_ref()))
        .ok_or_else(|| Error::not_found("There is no such rule."))
}

/// Writes a whole rule. The server takes 0 as "no limit of its own", which is also what the pages mean by an empty field.
async fn save(studio: &Studio, pattern: &str, rule: &Value) -> Result<Answer> {
    let number = |name: &str| rule[name].as_i64().unwrap_or(0).max(0);
    let keep = number("retention_seconds");
    let subscribe = back(&rule["subscribe"]);
    let sent = json!({
        "subscribe": if subscribe.is_null() {
            "authenticated".into()
        } else {
            subscribe
        },
        "publish": if rule["publish"].is_null() {
            "authenticated".into()
        } else {
            back(&rule["publish"])
        },
        "presence": if rule["presence"] == false { json!(false) } else { Value::Null },
        "keep": number("history"),
        "keep_seconds": if keep == 0 { Value::Null } else { json!(keep) },
        "description": text(rule, "description"),
        "most": number("subscription_limit"),
        "rate": number("publish_rate_limit"),
        "max_bytes": number("message_size_limit")
    });
    studio
        .ask("PUT", &format!("{RULES}/{}", encode(pattern)), Some(sent))
        .await?;
    studio
        .keep(
            "channel",
            pattern,
            &json!({"kind": rule["kind"].as_str().unwrap_or("public")}),
        )
        .await?;
    Ok(one(studio, pattern).await?.into())
}
