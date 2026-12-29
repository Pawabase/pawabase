//! Organizations' own sign-ins, for whoever runs the project.

use ax1s_db::{Record, sql};
use ax1s_http::{Status, delete, get, patch, post};
use serde_json::{Value, json};

use crate::auth::{
    orgs::roles_of,
    service::{Body, Svc, unprocessable},
    sso::{Connection, Said},
};
use crate::engine::{Admin, Error, Json, Result, app::audit};

async fn find(svc: &Svc, name: &str) -> Result<Connection> {
    Connection::find(&svc.app.db, name)
        .await?
        .ok_or_else(|| Error::not_found("There is no such connection."))
}

/// Lays `said` over a connection, keeps it, and shows what it is now.
async fn save(
    svc: &Svc,
    ctx: &Admin,
    mut connection: Connection,
    said: Said,
    new: bool,
) -> Result<Json<Value>> {
    let before = (!new).then(|| connection.clone());
    let settings = svc.settings().await?;
    let roles = roles_of(&svc.app.db, &settings.orgs, connection.org).await?;
    connection.apply(svc, said, &roles)?;
    let tx = svc.app.db.begin().await?;
    connection.save(&tx, before.as_ref()).await?;
    let now = Connection::find(&tx, &connection.name)
        .await?
        .ok_or_else(|| Error::not_found("There is no such connection."))?
        .view(svc);
    let mut about = now.clone();
    about.as_object_mut().map(|fields| fields.retain(|name, _| name != "settings"));
    let action = if new { "sso.created" } else { "sso.changed" };
    audit(&tx, ctx, action, &connection.name, about).await?;
    tx.commit().await?;
    Ok(Json(now))
}

/// `GET /auth/v1/manage/sso-connections`: all of them.
#[get("/auth/v1/manage/sso-connections")]
pub async fn connections(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let all = Connection::all(&svc.app.db).await?;
    Ok(Json(json!({"data": all.iter().map(|one| one.view(&svc)).collect::<Vec<_>>()})))
}

/// `GET /auth/v1/manage/sso-connections/{name}`: one of them.
#[get("/auth/v1/manage/sso-connections/{name}")]
pub async fn read_connection(svc: Svc, _: Admin, name: String) -> Result<Json<Value>> {
    Ok(Json(find(&svc, &name).await?.view(&svc)))
}

/// `POST /auth/v1/manage/sso-connections`: gives an organization its own sign-in. Each has one.
#[post("/auth/v1/manage/sso-connections")]
pub async fn create_connection(
    svc: Svc,
    ctx: Admin,
    Body(said): Body<Said>,
) -> Result<(Status, Json<Value>)> {
    let (Some(name), Some(slug)) = (&said.name, &said.organization) else {
        return Err(unprocessable("name and organization are needed."));
    };
    let org: i64 = svc
        .app
        .db
        .maybe::<Record>(sql!("SELECT id FROM auth.orgs WHERE slug = {slug}"))
        .await?
        .ok_or_else(|| Error::not_found("There is no such organization."))?
        .get(0);
    let connection = Connection::new(name, org)?;
    Ok((Status::CREATED, save(&svc, &ctx, connection, said, true).await?))
}

/// `PATCH /auth/v1/manage/sso-connections/{name}`: changes what is sent. Its name stays: it is in
/// the address the provider was given.
#[patch("/auth/v1/manage/sso-connections/{name}")]
pub async fn change_connection(
    svc: Svc,
    ctx: Admin,
    name: String,
    Body(said): Body<Said>,
) -> Result<Json<Value>> {
    let connection = find(&svc, &name).await?;
    save(&svc, &ctx, connection, said, false).await
}

/// `POST /auth/v1/manage/sso-connections/{name}/test`: whether its provider can be reached and is
/// who it says.
#[post("/auth/v1/manage/sso-connections/{name}/test")]
pub async fn test_connection(svc: Svc, _: Admin, name: String) -> Result<Json<Value>> {
    let connection = find(&svc, &name).await?;
    if !connection.complete() {
        return Ok(Json(json!({"ok": false, "problem": "the provider's details are missing"})));
    }
    Ok(Json(match svc.discovery.document(&connection.issuer).await {
        Ok(found) => json!({"ok": true, "authorize_endpoint": found.authorization_endpoint}),
        Err(problem) => json!({"ok": false, "problem": problem}),
    }))
}

/// `DELETE /auth/v1/manage/sso-connections/{name}`: removes one. People keep their accounts and
/// their places, and sign in another way.
#[delete("/auth/v1/manage/sso-connections/{name}")]
pub async fn delete_connection(svc: Svc, ctx: Admin, name: String) -> Result<Status> {
    let connection = find(&svc, &name).await?;
    let tx = svc.app.db.begin().await?;
    connection.remove(&tx).await?;
    audit(&tx, &ctx, "sso.deleted", &name, json!({})).await?;
    tx.commit().await?;
    Ok(Status::NO_CONTENT)
}
