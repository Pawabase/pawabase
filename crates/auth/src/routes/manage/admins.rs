//! Who may use Studio.

use axum::{
    Json,
    extract::{Path, Query},
    http::StatusCode,
};
use chrono::{DateTime, Utc};
use kernel::{Admin, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    admins::{POLICY, TOKEN, end},
    service::{Body, Svc, unprocessable},
    users,
};

/// The answer when there is no such admin.
fn nobody() -> Error {
    Error::not_found("There is no such admin.")
}

/// `GET /auth/v1/manage/admins`: all of them.
pub async fn list(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let rows = svc
        .app
        .db()
        .await?
        .query(
            "SELECT id, email, name, created_at, last_sign_in_at \
                FROM auth.admins ORDER BY created_at, id \
                LIMIT 200",
            &[],
        )
        .await?;
    let data: Vec<Value> = rows
        .iter()
        .map(|row| {
            json!({
                "id": row.get::<_, String>(0),
                "email": row.get::<_, String>(1),
                "name": row.get::<_, String>(2),
                "created_at": row.get::<_, DateTime<Utc>>(3),
                "last_sign_in_at": row.get::<_, Option<DateTime<Utc>>>(4),
            })
        })
        .collect();
    Ok(Json(
        json!({"page": 1, "per_page": 200, "total": data.len(), "data": data}),
    ))
}

/// A new admin.
#[derive(Deserialize)]
pub struct New {
    email: String,
    password: String,
    #[serde(default)]
    name: String,
}

/// `POST /auth/v1/manage/admins`: makes one.
pub async fn add(svc: Svc, ctx: Admin, Body(sent): Body<New>) -> Result<(StatusCode, Json<Value>)> {
    let (email, name) = (users::email(&sent.email)?, users::name(&sent.name)?);
    POLICY.check(&sent.password, &email)?;
    let hash = svc.passwords.hash(&sent.password).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            "INSERT INTO auth.admins (id, email, name, password) \
                VALUES ($1, $2, $3, $4) ON CONFLICT (lower(email)) DO NOTHING \
                RETURNING id, created_at",
            &[&users::new_id(), &email, &name, &hash],
        )
        .await?
        .ok_or_else(|| {
            Error::conflict("That address is an admin's already.").code("already_exists")
        })?;
    audit(&tx, &ctx, "admin.created", &email, json!({})).await?;
    tx.commit().await?;
    Ok((
        StatusCode::CREATED,
        Json(json!({
            "id": row.get::<_, String>(0),
            "email": email,
            "name": name,
            "created_at": row.get::<_, DateTime<Utc>>(1),
            "last_sign_in_at": null,
        })),
    ))
}

/// What can be changed.
#[derive(Deserialize)]
pub struct Change {
    password: Option<String>,
    name: Option<String>,
}

/// `PATCH /auth/v1/manage/admins/{id}`: a new password or name. A new password ends their sessions.
pub async fn change(
    svc: Svc,
    ctx: Admin,
    Path(id): Path<String>,
    Body(sent): Body<Change>,
) -> Result<StatusCode> {
    let name = sent.name.as_deref().map(users::name).transpose()?;
    if let Some(password) = &sent.password {
        POLICY.check(password, "")?;
    }
    let hash = match &sent.password {
        Some(password) => Some(svc.passwords.hash(password).await?),
        None => None,
    };
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let email: String = tx
        .query_opt(
            "UPDATE auth.admins SET name = coalesce($2, name), password = coalesce($3, \
                password) WHERE id = $1 RETURNING email",
            &[&id, &name, &hash],
        )
        .await?
        .ok_or_else(nobody)?
        .get(0);
    let over = if hash.is_some() {
        end(&tx, &id).await?
    } else {
        vec![]
    };
    audit(
        &tx,
        &ctx,
        "admin.changed",
        &email,
        json!({"password": hash.is_some(), "name": name}),
    )
    .await?;
    tx.commit().await?;
    drop(client);
    svc.app.end_sessions(&over, TOKEN).await?;
    Ok(StatusCode::NO_CONTENT)
}

/// The admin, when named in the query.
#[derive(Deserialize)]
pub struct Named {
    id: Option<String>,
}

/// `DELETE /auth/v1/manage/admins`: as [`remove`], with the id in the query.
pub async fn remove_named(svc: Svc, ctx: Admin, Query(sent): Query<Named>) -> Result<StatusCode> {
    remove(
        svc,
        ctx,
        Path(
            sent.id
                .ok_or_else(|| unprocessable("Say which admin: id."))?,
        ),
    )
    .await
}

/// `DELETE /auth/v1/manage/admins/{id}`: removes one. The last one stays.
pub async fn remove(svc: Svc, ctx: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    // all of them are held, so two admins cannot remove each other at once
    let all: Vec<String> = tx
        .query("SELECT id FROM auth.admins ORDER BY id FOR UPDATE", &[])
        .await?
        .iter()
        .map(|row| row.get(0))
        .collect();
    if !all.contains(&id) {
        return Err(nobody());
    }
    if all.len() == 1 {
        return Err(
            Error::conflict("This is the last admin: add another one first.").code("last_admin"),
        );
    }
    let over = end(&tx, &id).await?;
    let email: String = tx
        .query_one(
            "DELETE FROM auth.admins WHERE id = $1 RETURNING email",
            &[&id],
        )
        .await?
        .get(0);
    audit(&tx, &ctx, "admin.removed", &email, json!({})).await?;
    tx.commit().await?;
    drop(client);
    svc.app.end_sessions(&over, TOKEN).await?;
    Ok(StatusCode::NO_CONTENT)
}
