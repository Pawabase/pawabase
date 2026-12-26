//! The project's roles: what people may do in the app.

use axum::{Json, extract::Path, http::StatusCode};
use chrono::{DateTime, Utc};
use kernel::{Admin, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::Row;

use crate::{
    routes::manage::list::listed,
    service::{Body, Svc, title, unprocessable},
};

/// What [`role_view`] needs, from `auth.roles r`.
const ROLE: &str = "r.key, r.name, r.permissions, (SELECT count(*) FROM auth.user_roles u WHERE \
    u.role = r.key), r.created_at";

/// As Studio sees it, with how many people have it.
fn role_view(row: &Row) -> Value {
    json!({
        "key": row.get::<_, String>(0),
        "name": row.get::<_, String>(1),
        "permissions": row.get::<_, Vec<String>>(2),
        "users": row.get::<_, i64>(3),
        "created_at": row.get::<_, DateTime<Utc>>(4),
    })
}

/// The answer when there is no such role.
fn no_role() -> Error {
    Error::not_found("There is no such role.")
}

/// Checks a key and what it allows.
fn check_role(key: &str, permissions: &[String]) -> Result<()> {
    if !(1..=63).contains(&key.len())
        || !key
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
    {
        return Err(unprocessable(
            "A role's key is lowercase letters, digits, dashes and underscores.",
        ));
    }
    if permissions.len() > 200
        || permissions
            .iter()
            .any(|p| p.is_empty() || p.len() > 100 || !p.bytes().all(|b| b.is_ascii_graphic()))
    {
        return Err(unprocessable(
            "A role has at most 200 permissions, each a word like posts.write.",
        ));
    }
    Ok(())
}

/// `GET /auth/v1/manage/roles`: all of them.
pub async fn list_roles(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let rows = svc
        .app
        .db()
        .await?
        .query(
            &format!("SELECT {ROLE} FROM auth.roles r ORDER BY r.key LIMIT 1000"),
            &[],
        )
        .await?;
    let total = rows.len() as i64;
    Ok(listed(
        rows.iter().map(role_view).collect(),
        1,
        total,
        total,
    ))
}

/// A new role.
#[derive(Deserialize)]
pub struct NewRole {
    key: String,
    name: Option<String>,
    #[serde(default)]
    permissions: Vec<String>,
}

/// `POST /auth/v1/manage/roles`: makes one.
pub async fn create_role(
    svc: Svc,
    ctx: Admin,
    Body(new): Body<NewRole>,
) -> Result<(StatusCode, Json<Value>)> {
    check_role(&new.key, &new.permissions)?;
    let name = title(new.name.as_deref().unwrap_or(&new.key))?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            "INSERT INTO auth.roles (key, name, permissions) \
                VALUES ($1, $2, $3) ON CONFLICT DO NOTHING \
                RETURNING key, name, permissions, 0::bigint, created_at",
            &[&new.key, &name, &new.permissions],
        )
        .await?
        .ok_or_else(|| Error::conflict("There is a role with that key.").code("already_exists"))?;
    audit(
        &tx,
        &ctx,
        "role.created",
        &new.key,
        json!({"permissions": new.permissions}),
    )
    .await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(role_view(&row))))
}

/// What changes.
#[derive(Deserialize)]
pub struct RoleChange {
    name: Option<String>,
    permissions: Option<Vec<String>>,
}

/// `PATCH /auth/v1/manage/roles/{key}`: changes one.
pub async fn change_role(
    svc: Svc,
    ctx: Admin,
    Path(key): Path<String>,
    Body(change): Body<RoleChange>,
) -> Result<Json<Value>> {
    if let Some(permissions) = &change.permissions {
        check_role(&key, permissions)?;
    }
    let name = change.name.as_deref().map(title).transpose()?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            &format!(
                "UPDATE auth.roles r SET name = coalesce($2, name), \
                    permissions = coalesce($3, permissions) \
                    WHERE key = $1 RETURNING {ROLE}"
            ),
            &[&key, &name, &change.permissions],
        )
        .await?
        .ok_or_else(no_role)?;
    audit(
        &tx,
        &ctx,
        "role.changed",
        &key,
        json!({"name": name, "permissions": change.permissions}),
    )
    .await?;
    tx.commit().await?;
    Ok(Json(role_view(&row)))
}

/// `DELETE /auth/v1/manage/roles/{key}`: deletes one, unless new people get it.
pub async fn delete_role(svc: Svc, ctx: Admin, Path(key): Path<String>) -> Result<StatusCode> {
    if svc.settings().await?.default_roles.contains(&key) {
        return Err(Error::conflict(
            "New people get this role: change that in the settings first.",
        )
        .code("role_in_use"));
    }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    if tx
        .execute("DELETE FROM auth.roles WHERE key = $1", &[&key])
        .await?
        == 0
    {
        return Err(no_role());
    }
    audit(&tx, &ctx, "role.deleted", &key, json!({})).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
