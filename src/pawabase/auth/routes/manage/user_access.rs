//! How a person gets in: their sessions and their second step.

use crate::engine::Json;
use crate::engine::{Admin, Result, app::audit, events::Events};
use ax1s_db::{Executor, Record, sql};
use ax1s_http::{Status, delete, get, post, routes};
use serde_json::{Value, json};

use crate::auth::{mfa, routes::manage::users::nobody, service::Svc, sessions};

/// Refuses an id that is nobody's.
async fn known(db: &dyn Executor, id: &str) -> Result<()> {
    db.maybe::<Record>(sql!("SELECT 1 FROM auth.users WHERE id = {id}"))
        .await?
        .map(|_| ())
        .ok_or_else(nobody)
}

/// `POST /auth/v1/manage/users/{id}/sign-out`: ends all their sessions.
#[post("/auth/v1/manage/users/{id}/sign-out")]
pub async fn sign_out(svc: Svc, ctx: Admin, id: String) -> Result<Json<Value>> {
    let db = &svc.app.db;
    known(db, &id).await?;
    let over = sessions::end_all(db, &id).await?;
    let ended = over.sessions.len();
    audit(db, &ctx, "user.signed_out", &id, json!({"sessions": ended})).await?;
    drop(db);
    svc.ended(over).await?;
    Ok(Json(json!({"ended": ended})))
}

/// `GET /auth/v1/manage/users/{id}/sessions`: where they are signed in.
#[get("/auth/v1/manage/users/{id}/sessions")]
pub async fn user_sessions(svc: Svc, _: Admin, id: String) -> Result<Json<Value>> {
    let db = &svc.app.db;
    known(db, &id).await?;
    Ok(Json(json!({"data": sessions::list(db, &id, None).await?})))
}

/// `DELETE /auth/v1/manage/users/{id}/mfa`: takes their second step away, for someone who lost both
/// their authenticator and their recovery codes.
#[delete("/auth/v1/manage/users/{id}/mfa")]
pub async fn remove_mfa(svc: Svc, ctx: Admin, id: String) -> Result<Status> {
    let db = &svc.app.db;
    let tx = db.begin().await?;
    known(&tx, &id).await?;
    mfa::remove(&tx, &id).await?;
    audit(&tx, &ctx, "user.mfa_removed", &id, json!({})).await?;
    Events::emit(&tx, "auth.user.mfa_disabled", &json!({"user_id": id}), ctx.actor(), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}
