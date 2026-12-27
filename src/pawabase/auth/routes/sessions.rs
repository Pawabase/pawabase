//! Where someone is signed in, and what happened to their account.

use ax1s_http::{Status, delete, get};
use crate::engine::{Json};
use crate::engine::{Ctx, Error, Result};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

use crate::auth::{
    history::{self, Entry},
    service::Svc,
    sessions,
};

/// `GET /auth/v1/sessions`: where one is signed in now.
#[get("/auth/v1/sessions")]
pub async fn my_sessions(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    Ok(Json(json!({
        "data": sessions::list(&client, &user.id, Some(&ctx.user()?.session)).await?,
    })))
}

/// `DELETE /auth/v1/sessions/{id}`: signs out somewhere else.
#[delete("/auth/v1/sessions/{id}")]
pub async fn end_session(svc: Svc, ctx: Ctx, id: String) -> Result<Status> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let over = sessions::end(&client, "user_id = $1 AND id = $2", &[&user.id, &id]).await?;
    if over.sessions.is_empty() {
        return Err(Error::not_found("There is no such session."));
    }
    history::note(&client, &ctx, true, Entry::of("sign_out", "other", &user)).await?;
    drop(client);
    svc.ended(over).await?;
    Ok(Status::NO_CONTENT)
}

/// `GET /auth/v1/history`: the last 50 things that happened to one's account.
#[get("/auth/v1/history")]
pub async fn my_history(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let rows = client
        .query(
            "SELECT kind, method, success, reason, ip, user_agent, at \
                FROM auth.history WHERE user_id = $1 \
                ORDER BY id DESC LIMIT 50",
            &[&user.id],
        )
        .await?;
    let data: Vec<Value> = rows
        .iter()
        .map(|row| {
            json!({
                "kind": row.get::<_, String>(0),
                "method": row.get::<_, String>(1),
                "success": row.get::<_, bool>(2),
                "reason": row.get::<_, Option<String>>(3),
                "ip": row.get::<_, Option<String>>(4),
                "user_agent": row.get::<_, Option<String>>(5),
                "at": row.get::<_, DateTime<Utc>>(6),
            })
        })
        .collect();
    Ok(Json(json!({"data": data})))
}
