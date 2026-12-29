//! Machines and their keys, for Studio and the project's own servers.

use ax1s_http::{Status, delete, get, patch, post};
use serde_json::{Value, json};

use crate::auth::{
    keys::{self, Change, Limits, MACHINE_SESSION, New, Owner},
    service::{Body, Svc, unprocessable},
};
use crate::engine::{Admin, Error, Json, Result, app::audit};

/// `GET /auth/v1/manage/machines`: all of them, newest first.
#[get("/auth/v1/manage/machines")]
pub async fn machines(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let data: Vec<Value> =
        keys::machines(&svc.app.db).await?.iter().map(keys::Machine::view).collect();
    Ok(Json(json!({"data": data})))
}

/// `POST /auth/v1/manage/machines`: makes one. It has no keys yet.
#[post("/auth/v1/manage/machines")]
pub async fn create_machine(
    svc: Svc,
    ctx: Admin,
    Body(new): Body<Change>,
) -> Result<(Status, Json<Value>)> {
    let rules = svc.settings().await?.machines.clone();
    if !rules.enabled {
        return Err(turned_off());
    }
    if new.name.is_none() {
        return Err(unprocessable("A name is needed."));
    }
    let tx = svc.app.db.begin().await?;
    let id = crate::engine::id();
    let made = new.save(&tx, &id, ctx.actor()).await?;
    let there: i64 = tx.value(ax1s_db::sql!("SELECT count(*) FROM auth.machines")).await?;
    if there > rules.max_machines {
        return Err(Error::conflict(format!(
            "There can be at most {} machines. Delete one first.",
            rules.max_machines
        ))
        .code("too_many_machines"));
    }
    audit(&tx, &ctx, "machine.created", &id, json!({"name": made.name})).await?;
    tx.commit().await?;
    Ok((Status::CREATED, Json(made.view())))
}

fn turned_off() -> Error {
    Error::forbidden("Machines are turned off for this project.").code("machines_disabled")
}

/// `GET /auth/v1/manage/machines/{id}`: one, with its keys.
#[get("/auth/v1/manage/machines/{id}")]
pub async fn read_machine(svc: Svc, _: Admin, id: String) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let mut view = keys::machine(db, &id).await?.view();
    view["key_list"] = json!(keys::list(db, "k.machine_id = $1", &id, 200).await?);
    Ok(Json(view))
}

/// `PATCH /auth/v1/manage/machines/{id}`: changes one, or stops it with `{"disabled": true}`.
#[patch("/auth/v1/manage/machines/{id}")]
pub async fn change_machine(
    svc: Svc,
    ctx: Admin,
    id: String,
    Body(change): Body<Change>,
) -> Result<Json<Value>> {
    let tx = svc.app.db.begin().await?;
    let before = keys::machine(&tx, &id).await?;
    // what it is does not change
    let change = Change { kind: None, ..change };
    let after = change.save(&tx, &id, None).await?;
    let (was, is) = (before.view(), after.view());
    let changed: Vec<&String> = is
        .as_object()
        .into_iter()
        .flatten()
        .filter(|(key, value)| was[key.as_str()] != **value)
        .map(|(key, _)| key)
        .collect();
    audit(&tx, &ctx, "machine.changed", &id, json!({"changed": changed})).await?;
    tx.commit().await?;
    match (before.disabled_at.is_some(), after.disabled_at.is_some()) {
        (false, true) => stop_tokens(&svc, &id).await?,
        (true, false) => {
            svc.app.sessions_again(&sessions_of(&svc, &id).await?).await?;
        }
        _ => {}
    }
    svc.keys_changed().await?;
    Ok(Json(is))
}

/// What the tokens of a machine's keys name as their session.
async fn sessions_of(svc: &Svc, machine: &str) -> Result<Vec<String>> {
    Ok(svc
        .app
        .db
        .values(ax1s_db::sql!(
            "SELECT {MACHINE_SESSION} || id FROM auth.keys \
                WHERE machine_id = {machine} AND revoked_at IS NULL"
        ))
        .await?)
}

/// Has the tokens a machine got for its keys refused, before they run out.
async fn stop_tokens(svc: &Svc, machine: &str) -> Result<()> {
    svc.app.end_sessions(&sessions_of(svc, machine).await?, keys::LONGEST_TOKEN).await
}

/// `DELETE /auth/v1/manage/machines/{id}`: deletes one, with its keys.
#[delete("/auth/v1/manage/machines/{id}")]
pub async fn delete_machine(svc: Svc, ctx: Admin, id: String) -> Result<Status> {
    let machine = keys::machine(&svc.app.db, &id).await?;
    stop_tokens(&svc, &id).await?;
    let tx = svc.app.db.begin().await?;
    tx.run(ax1s_db::sql!("DELETE FROM auth.machines WHERE id = {id}")).await?;
    audit(&tx, &ctx, "machine.deleted", &id, json!({"name": machine.name})).await?;
    tx.commit().await?;
    svc.keys_changed().await?;
    Ok(Status::NO_CONTENT)
}

/// `POST /auth/v1/manage/machines/{id}/keys`: makes a key for one. It is in the answer, and
/// nowhere after that.
#[post("/auth/v1/manage/machines/{id}/keys")]
pub async fn create_machine_key(
    svc: Svc,
    ctx: Admin,
    id: String,
    Body(new): Body<New>,
) -> Result<(Status, Json<Value>)> {
    let rules = svc.settings().await?.machines.clone();
    if !rules.enabled {
        return Err(turned_off());
    }
    let tx = svc.app.db.begin().await?;
    keys::machine(&tx, &id).await?;
    let limits = Limits { keys: rules.max_keys_per_machine, days: rules.max_days };
    let mut made = new.make(&tx, Owner::Machine(&id), None, limits).await?;
    audit(&tx, &ctx, "machine.key_created", &id, json!({"key": made["id"]})).await?;
    tx.commit().await?;
    made["client_id"] = json!(id);
    Ok((Status::CREATED, Json(made)))
}

/// `DELETE /auth/v1/manage/machines/{id}/keys/{key}`: takes one back.
#[delete("/auth/v1/manage/machines/{id}/keys/{key}")]
pub async fn revoke_machine_key(svc: Svc, ctx: Admin, id: String, key: String) -> Result<Status> {
    let db = &svc.app.db;
    keys::revoke(db, &key, "machine_id = $2", &id).await?;
    audit(db, &ctx, "machine.key_revoked", &id, json!({"key": key})).await?;
    let session = format!("{MACHINE_SESSION}{key}");
    svc.app.end_sessions(&[session], keys::LONGEST_TOKEN).await?;
    svc.keys_changed().await?;
    Ok(Status::NO_CONTENT)
}
