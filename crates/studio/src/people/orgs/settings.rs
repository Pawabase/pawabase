//! The roles and permissions every organization has. They are part of the project's sign-in settings, not rows of an organization.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::nothing;
use crate::client::Studio;
use crate::request::text;

/// Those settings, as the sign-in part reads them.
pub async fn org_settings(studio: &Studio) -> Result<auth::Orgs> {
    serde_json::from_value(studio.get("/auth/v1/manage/settings").await?["orgs"].take())
        .map_err(Error::internal)
}
/// Changes some of them; the rest stay.
async fn save_orgs(studio: &Studio, change: Value) -> Result<()> {
    studio
        .ask(
            "PATCH",
            "/auth/v1/manage/settings",
            Some(json!({"orgs": change})),
        )
        .await
        .map(|_| ())
}
/// `/studio/api/auth/org-roles…`: reads, makes, changes or deletes a role, and answers with all of them. A built-in one that was changed says so.
pub async fn org_roles(studio: &Studio, method: &str, rest: &[&str], body: Value) -> Result<Value> {
    let orgs = org_settings(studio).await?;
    match (method, rest) {
        ("GET", []) => {}
        ("PUT" | "DELETE", [key]) => {
            let mut roles: Vec<Value> = orgs
                .roles
                .iter()
                .map(|role| json!(role))
                .filter(|role| role["key"] != json!(key))
                .collect();
            if method == "PUT" {
                roles.push(json!({
                    "key": key,
                    "name": body["name"].as_str().filter(|n| !n.is_empty()).unwrap_or(key),
                    "description": text(&body, "description"),
                    "permissions": body["permissions"]
                }));
            }
            save_orgs(studio, json!({"roles": roles})).await?;
        }
        _ => return Err(nothing()),
    }
    let orgs = org_settings(studio).await?;
    Ok(json!({
        "data": auth::project_roles(&orgs)
            .iter()
            .map(|role| {
                let mut view = role.view();
                view["customized"] = json!(
                    role.source == "built-in" && orgs.roles.iter().any(|o| o.key == role.key)
                );
                view
            })
            .collect::<Vec<_>>()
    }))
}

/// `/studio/api/auth/org-permissions…`: the same for the permissions roles can have. Those that start with `org:` are the server's own.
pub async fn org_permissions(
    studio: &Studio,
    method: &str,
    rest: &[&str],
    body: Value,
) -> Result<Value> {
    let orgs = org_settings(studio).await?;
    match (method, rest) {
        ("GET", []) => {}
        ("PUT" | "DELETE", [key]) => {
            let mut all: Vec<Value> = orgs
                .permissions
                .iter()
                .map(|permission| json!(permission))
                .filter(|permission| permission["key"] != json!(key))
                .collect();
            if method == "PUT" {
                all.push(json!({"key": key, "description": text(&body, "description")}));
            }
            save_orgs(studio, json!({"permissions": all})).await?;
        }
        _ => return Err(nothing()),
    }
    Ok(json!({
        "data": auth::catalog(&org_settings(studio).await?).iter().map(|(key, about)| json!({"key": key, "description": about, "system": key.starts_with("org:")})).collect::<Vec<_>>()
    }))
}
