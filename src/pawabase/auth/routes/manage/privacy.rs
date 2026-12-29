//! Handing over and erasing what is kept about one person.

use ax1s_http::{get, post};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    privacy::{self, Request},
    routes::manage::users::nobody,
    service::{Body, Svc},
    users::User,
};
use crate::engine::{Admin, Error, Json, Result, app::audit, people::Person};

/// `GET /auth/v1/manage/data-requests`: the last 500 times this was done.
#[get("/auth/v1/manage/data-requests")]
pub async fn data_requests(svc: Svc, _: Admin) -> Result<Json<Value>> {
    Ok(Json(json!({"data": privacy::list(&svc.app.db, 500).await?})))
}

/// `POST /auth/v1/manage/users/{id}/export`: everything kept about someone.
#[post("/auth/v1/manage/users/{id}/export")]
pub async fn export_user(svc: Svc, ctx: Admin, id: String) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let user = User::by_id(db, &id).await?.ok_or_else(nobody)?;
    let (data, result) = privacy::copy(&svc, &user).await?;
    let who = Person { id: user.id, email: user.email };
    let request = Request { kind: "export", who: &who, by: ctx.actor(), result }.save(db).await?;
    audit(db, &ctx, "user.exported", &id, json!({})).await?;
    Ok(Json(json!({"request": request, "data": data})))
}

/// The person's address once more, so that nobody erases the wrong one.
#[derive(Deserialize)]
pub struct Confirm {
    #[serde(default)]
    confirm: String,
}

/// `POST /auth/v1/manage/users/{id}/erase`: forgets someone for good. A guest, who has no address,
/// is confirmed with their id.
#[post("/auth/v1/manage/users/{id}/erase")]
pub async fn erase_user(
    svc: Svc,
    ctx: Admin,
    id: String,
    Body(sent): Body<Confirm>,
) -> Result<Json<Value>> {
    let user = User::by_id(&svc.app.db, &id).await?.ok_or_else(nobody)?;
    let wanted = user.email.as_deref().unwrap_or(&user.id);
    if !sent.confirm.trim().eq_ignore_ascii_case(wanted) {
        return Err(Error::invalid("Send the person's email address as confirm to erase them.")
            .code("not_confirmed"));
    }
    Ok(Json(json!({"request": privacy::erase(&svc, &ctx, &user).await?})))
}
