//! Roles an organization made for itself, beside those every organization has.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::people::orgs::Done;
use crate::people::orgs::settings::org_settings;
use crate::request::text;

/// Makes a role or changes it. A role that comes from the project is not changed here: it would change for everyone.
pub async fn save(studio: &Studio, id: i64, key: &str, body: Value) -> Result<Done> {
    let orgs = org_settings(studio).await?;
    auth::role_key(key)?;
    if auth::project_roles(&orgs).iter().any(|r| r.key == key) {
        return Err(Error::conflict(
            "Every organization has that role; it cannot be changed here.",
        ));
    }
    let wanted: Vec<String> =
        serde_json::from_value(body["permissions"].clone()).unwrap_or_default();
    let permissions = auth::check_permissions(&orgs, &wanted)?;
    studio
        .db()
        .await?
        .execute(
            "INSERT INTO auth.org_roles (org_id, key, name, description, \
             permissions) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (org_id, key) DO UPDATE SET \
             name = excluded.name, description = excluded.description, permissions = \
             excluded.permissions",
            &[
                &id,
                &key,
                &body["name"]
                    .as_str()
                    .filter(|n| !n.is_empty())
                    .unwrap_or(key),
                &text(&body, "description"),
                &permissions,
            ],
        )
        .await?;
    Ok((
        "role.saved",
        key.into(),
        json!({"permissions": permissions}),
    ))
}

/// Deletes a role nobody has any more.
pub async fn remove(studio: &Studio, id: i64, key: &str) -> Result<Done> {
    let used: bool = studio
        .db()
        .await?
        .query_one(
            "SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id \
             = $1 AND role = $2) OR EXISTS (SELECT 1 FROM auth.org_teams WHERE org_id = $1 AND \
             role = $2)",
            &[&id, &key],
        )
        .await?
        .get(0);
    if used {
        return Err(
            Error::conflict("Someone has this role: give them another one first.").code("in_use"),
        );
    }
    studio
        .db()
        .await?
        .execute(
            "DELETE FROM auth.org_roles WHERE org_id = $1 AND key = $2",
            &[&id, &key],
        )
        .await?;
    Ok(("role.deleted", key.into(), json!({})))
}
