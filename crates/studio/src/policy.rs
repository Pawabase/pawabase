//! Policies as Studio writes them, and as the data API reads them. Studio has a few short words more.

use kernel::{Error, Result, policy::Cond};
use serde_json::{Map, Value, json};
use crate::{Answer, S, nothing, text};

/// `owner` alone means the table's own field for it.
pub fn translate(policy: &Value, owner: Option<&str>) -> Result<Value> {
    Ok(match policy {
        Value::Null => json!("authenticated"),
        Value::Array(all) => json!({"all": all.iter().map(|p| translate(p, owner)).collect::<Result<Vec<_>>>()?}),
        Value::Object(map) => {
            let mut out = Map::new();
            for (key, value) in map {
                out.insert(key.clone(), match (key.as_str(), value) {
                    ("all" | "any", Value::Array(list)) => json!(list.iter().map(|p| translate(p, owner)).collect::<Result<Vec<_>>>()?),
                    ("not", v) => translate(v, owner)?,
                    ("policy", Value::String(_)) => return translate(value, owner),
                    ("owner", Value::Bool(true)) => json!(owner.unwrap_or("owner_id")),
                    (_, v) => v.clone(),
                });
            }
            Value::Object(out)
        }
        Value::String(word) => match word.as_str() {
            "owner" => json!({"owner": owner.unwrap_or("owner_id")}),
            "org" => json!({"org": "org_id"}),
            "mfa" => json!({"aal": "aal2"}),
            "deny" => json!(false),
            "anonymous" => json!({"authenticated": false}),
            _ => match word.split_once(':') {
                Some((kind @ ("role" | "permission" | "owner" | "org" | "org_role" | "org_permission" | "team" | "kind"), what)) if !what.is_empty() => json!({kind: what}),
                Some(("scope", _)) => return Err(Error::invalid("Keys have no scopes here: use a role, a permission or a named policy.")),
                _ => policy.clone(),
            },
        },
        other => other.clone(),
    })
}

fn shown(row: &Value, kept: Option<&Value>) -> Value {
    let stored = row["condition"].clone();
    // as it was written, unless it was changed elsewhere since
    let condition = kept.map(|k| k["condition"].clone()).filter(|c| translate(c, None).ok().as_ref() == Some(&stored)).unwrap_or(stored);
    json!({"id": kept.map_or(row["name"].clone(), |k| k["id"].clone()), "name": row["name"], "description": row["description"], "condition": condition, "created_at": row["created_at"], "updated_at": row["updated_at"]})
}
pub async fn all(s: &S) -> Result<Vec<Value>> {
    let kept = s.kept("policy").await?;
    let rows = s.rows("SELECT to_jsonb(p) FROM pb.policies p ORDER BY name LIMIT 2000", &[]).await?;
    Ok(rows.iter().map(|r| shown(r, kept.iter().find(|k| k["name"] == r["name"]))).collect())
}
pub async fn answer(s: &S, method: &str, p: &[&str], body: Value) -> Result<Answer> {
    let one = async |name: &str| -> Result<Value> { all(s).await?.into_iter().find(|r| r["name"] == name || r["id"] == name).ok_or_else(|| Error::not_found(format!("There is no policy called \"{name}\"."))) };
    Ok(match (method, &p[1..]) {
        ("GET", []) => json!({"data": all(s).await?}),
        ("GET", [name]) => one(name).await?,
        ("POST", []) | ("PUT" | "PATCH", [_]) => {
            let old = if method == "POST" { None } else { Some(one(p[1]).await?) };
            let name = body["name"].as_str().map(str::trim).filter(|n| !n.is_empty()).or(old.as_ref().map(|o| text(o, "name"))).unwrap_or_default().to_owned();
            let condition = body.get("condition").cloned().or(old.as_ref().map(|o| o["condition"].clone())).unwrap_or(Value::Null);
            let description = body["description"].as_str().or(old.as_ref().map(|o| text(o, "description"))).unwrap_or_default().to_owned();
            let made = translate(&condition, None)?;
            Cond::read(&made)?;
            match &old {
                None => { s.ask("POST", "/rest/v1/manage/policies", Some(json!({"name": name, "condition": made, "description": description}))).await?; }
                Some(old) => { let was = text(old, "name"); s.ask("PATCH", &format!("/rest/v1/manage/policies/{}", crate::encode(was)), Some(json!({"condition": made, "description": description}))).await?; if was != name { return Err(Error::invalid("A policy keeps its name: tables and buckets use it by that.")); } }
            }
            s.keep("policy", &name, &json!({"condition": condition})).await?;
            one(&name).await?
        }
        ("DELETE", [name]) => {
            let name = text(&one(name).await?, "name").to_owned();
            s.ask("DELETE", &format!("/rest/v1/manage/policies/{}", crate::encode(&name)), None).await?;
            s.forget("policy", &name).await?;
            json!({"deleted": name})
        }
        _ => return Err(nothing()),
    }.into())
}
