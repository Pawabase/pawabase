//! The project's named policies: the server keeps the rule, and Studio beside it how it was written.

use kernel::policy::Cond;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, nothing};
use crate::client::Studio;
use crate::request::{encode, text};

mod words;

pub use words::translate;

fn shown(row: &Value, kept: Option<&Value>) -> Value {
    let stored = row["condition"].clone();
    // as it was written, unless it was changed elsewhere since
    let condition = kept
        .map(|k| k["condition"].clone())
        .filter(|c| translate(c, None).ok().as_ref() == Some(&stored))
        .unwrap_or(stored);
    json!({
        "id": kept.map_or(row["name"].clone(), |k| k["id"].clone()),
        "name": row["name"],
        "description": row["description"],
        "condition": condition,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"]
    })
}

/// Every named policy, by name.
pub async fn all(studio: &Studio) -> Result<Vec<Value>> {
    let kept = studio.kept("policy").await?;
    let rows = studio
        .rows(
            "SELECT to_jsonb(p) FROM pb.policies p ORDER BY name LIMIT 2000",
            &[],
        )
        .await?;
    Ok(rows
        .iter()
        .map(|r| shown(r, kept.iter().find(|k| k["name"] == r["name"])))
        .collect())
}

/// Finds a policy by its name, or by the id Studio knows it by.
async fn find(studio: &Studio, name: &str) -> Result<Value> {
    all(studio)
        .await?
        .into_iter()
        .find(|row| row["name"] == name || row["id"] == name)
        .ok_or_else(|| Error::not_found(format!("There is no policy called \"{name}\".")))
}

/// `/studio/api/platform/policies…`.
pub async fn answer(studio: &Studio, method: &str, parts: &[&str], body: Value) -> Result<Answer> {
    Ok(match (method, &parts[1..]) {
        ("GET", []) => json!({"data": all(studio).await?}),
        ("GET", [name]) => find(studio, name).await?,
        ("POST", []) => save(studio, None, body).await?,
        ("PUT" | "PATCH", [name]) => save(studio, Some(name), body).await?,
        ("DELETE", [name]) => remove(studio, name).await?,
        _ => return Err(nothing()),
    }
    .into())
}

/// Makes a policy, or changes the one that is called `existing`. What the change leaves out stays as it was.
async fn save(studio: &Studio, existing: Option<&str>, body: Value) -> Result<Value> {
    let old = match existing {
        None => None,
        Some(name) => Some(find(studio, name).await?),
    };
    let name = body["name"]
        .as_str()
        .map(str::trim)
        .filter(|name| !name.is_empty())
        .or(old.as_ref().map(|old| text(old, "name")))
        .unwrap_or_default()
        .to_owned();
    let condition = body
        .get("condition")
        .cloned()
        .or(old.as_ref().map(|old| old["condition"].clone()))
        .unwrap_or(Value::Null);
    let description = body["description"]
        .as_str()
        .or(old.as_ref().map(|old| text(old, "description")))
        .unwrap_or_default()
        .to_owned();
    let made = translate(&condition, None)?;
    // read here first, so a rule that makes no sense is refused before anything is sent on
    Cond::read(&made)?;
    match &old {
        None => {
            let sent = json!({"name": name, "condition": made, "description": description});
            studio
                .ask("POST", "/rest/v1/manage/policies", Some(sent))
                .await?;
        }
        Some(old) => {
            let was = text(old, "name");
            let sent = json!({"condition": made, "description": description});
            studio
                .ask(
                    "PATCH",
                    &format!("/rest/v1/manage/policies/{}", encode(was)),
                    Some(sent),
                )
                .await?;
            if was != name {
                return Err(Error::invalid(
                    "A policy keeps its name: tables and buckets use it by that.",
                ));
            }
        }
    }
    studio
        .keep("policy", &name, &json!({"condition": condition}))
        .await?;
    find(studio, &name).await
}

/// Deletes a policy, and what was written beside it. The server refuses while something still uses it.
pub async fn remove(studio: &Studio, name: &str) -> Result<Value> {
    let name = text(&find(studio, name).await?, "name").to_owned();
    studio
        .ask(
            "DELETE",
            &format!("/rest/v1/manage/policies/{}", encode(&name)),
            None,
        )
        .await?;
    studio.forget("policy", &name).await?;
    Ok(json!({"deleted": name}))
}
