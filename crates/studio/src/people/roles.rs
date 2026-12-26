//! The project's roles, and what each of them may do.

use kernel::Result;
use serde_json::{Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;
use crate::request::{encode, text};

/// Every role with how many have it, and every permission that is given to anyone.
pub async fn list(studio: &Studio) -> Result<Value> {
    Ok(json!({
        "data": studio.rows("SELECT jsonb_build_object('name', r.key, 'description', \
                 r.description, 'permissions', r.permissions, 'members', (SELECT count(*) FROM \
                 auth.user_roles u WHERE u.role = r.key)) FROM auth.roles r ORDER BY r.key LIMIT \
                 1000", &[]).await?,
        "permissions": studio
            .rows(
                "SELECT to_jsonb(p) FROM (SELECT unnest(permissions) p FROM \
                 auth.roles UNION SELECT unnest(permissions) FROM auth.users) x ORDER BY p",
                &[],
            )
            .await?
    }))
}

/// Makes a role or changes it: the page saves both the same way.
pub async fn save(studio: &Studio, body: Value) -> Result<Value> {
    let name = text(&body, "name").trim();
    let there = studio
        .row(
            "SELECT to_jsonb(key) FROM auth.roles WHERE key = $1",
            &[&name],
        )
        .await?
        .is_some();
    if there {
        studio
            .ask(
                "PATCH",
                &format!("/auth/v1/manage/roles/{}", encode(name)),
                Some(json!({"permissions": body["permissions"]})),
            )
            .await?;
    } else {
        studio
            .ask(
                "POST",
                "/auth/v1/manage/roles",
                Some(json!({"key": name, "permissions": body["permissions"]})),
            )
            .await?;
    }
    studio
        .db()
        .await?
        .execute(
            "UPDATE auth.roles SET description = $2 WHERE key = $1",
            &[&name, &text(&body, "description")],
        )
        .await?;
    Ok(json!({
        "name": name,
        "description": body["description"],
        "permissions": body["permissions"]
    }))
}

/// Deletes a role. Whoever had it has it no more.
pub async fn remove(studio: &Studio, name: &str) -> Result<Answer> {
    studio
        .ask(
            "DELETE",
            &format!("/auth/v1/manage/roles/{}", encode(name)),
            None,
        )
        .await?;
    done()
}
