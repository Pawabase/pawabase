//! Reusable field sets (`schemas`) and dashboards: Studio makes them, reads them and changes them, and the server only keeps them.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, nothing};
use crate::client::Studio;
use crate::request::text;

/// Finds one by what its address has: a field set goes by its name, a dashboard by its id.
async fn find(studio: &Studio, kind: &str, key: &str) -> Result<Value> {
    studio
        .kept_by_key(kind, key)
        .await?
        .ok_or_else(|| Error::not_found(format!("There is no {kind} called \"{key}\".")))
}

/// `/studio/api/platform/schemas…` and `/studio/api/platform/dashboards…`.
pub async fn answer(studio: &Studio, method: &str, parts: &[&str], body: Value) -> Result<Answer> {
    let (kind, kind_name) = (
        parts[0],
        if parts[0] == "schemas" {
            "schema"
        } else {
            "dashboard"
        },
    );
    Ok(match (method, &parts[1..]) {
        ("GET", []) => json!({"data": studio.kept(kind_name).await?}),
        ("GET", [key]) => find(studio, kind_name, key).await?,
        ("POST", []) => {
            let name = text(&body, "name").trim().to_owned();
            if name.is_empty() || name.len() > 120 {
                return Err(Error::invalid("Give it a name."));
            }
            if studio.kept_one(kind_name, &name).await?.is_some() {
                return Err(Error::conflict(format!(
                    "There is a {kind_name} called \"{name}\" already."
                ))
                .code("already_exists"));
            }
            let made = studio.keep(kind_name, &name, &body).await?;
            studio
                .audit(&format!("{kind}.created"), &name, json!({}))
                .await?;
            made
        }
        ("PUT" | "PATCH", [key]) => {
            let mut now = find(studio, kind_name, key).await?;
            let name = text(&now, "name").to_owned();
            if let (Some(now), Some(new)) = (now.as_object_mut(), body.as_object()) {
                if method == "PUT" {
                    now.clear();
                }
                for (k, v) in new {
                    now.insert(k.clone(), v.clone());
                }
            }
            let new = body["name"]
                .as_str()
                .filter(|n| !n.is_empty())
                .unwrap_or(&name)
                .to_owned();
            if new != name {
                studio
                    .db()
                    .await?
                    .execute(
                        "UPDATE studio.kept SET name = $3 WHERE kind = $1 AND name = $2",
                        &[&kind_name, &name, &new],
                    )
                    .await?;
            }
            let made = studio.keep(kind_name, &new, &now).await?;
            studio
                .audit(&format!("{kind}.updated"), &new, json!({}))
                .await?;
            made
        }
        ("DELETE", [key]) => {
            let name = text(&find(studio, kind_name, key).await?, "name").to_owned();
            studio.forget(kind_name, &name).await?;
            studio
                .audit(&format!("{kind}.deleted"), &name, json!({}))
                .await?;
            json!({"deleted": name})
        }
        _ => return Err(nothing()),
    }
    .into())
}
