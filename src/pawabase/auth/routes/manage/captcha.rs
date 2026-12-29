//! What bot protection has been doing, for Studio.

use ax1s_db::{Record, sql};
use ax1s_http::{Query, Status, delete, get};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{captcha, service::Svc};
use crate::engine::{Admin, Json, Result, app::audit};

/// How far back.
#[derive(Deserialize)]
pub struct Since {
    hours: Option<i64>,
}

/// `GET /auth/v1/manage/captcha`: counts by the hour, who is blocked now, the latest refusals, and
/// how the provider is.
#[get("/auth/v1/manage/captcha")]
pub async fn overview(svc: Svc, _: Admin, Query(since): Query<Since>) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let memory = &svc.captcha.memory;
    let recent = svc
        .app
        .db
        .all::<Record>(sql!(
            "SELECT id, at, method, email, reason, ip, user_agent FROM auth.history \
                WHERE kind = 'captcha' ORDER BY id DESC LIMIT 50"
        ))
        .await?;
    let recent: Vec<Value> = recent
        .iter()
        .map(|row| {
            json!({
                "id": row.get::<_, i64>(0),
                "at": row.get::<_, DateTime<Utc>>(1),
                "method": row.get::<_, String>(2),
                "email": row.get::<_, Option<String>>(3),
                "reason": row.get::<_, Option<String>>(4),
                "ip": row.get::<_, Option<String>>(5),
                "user_agent": row.get::<_, Option<String>>(6),
            })
        })
        .collect();
    Ok(Json(json!({
        "settings": settings.captcha.admin_view(),
        "health": captcha::health(&svc, &settings.captcha),
        "stats": memory.statistics(since.hours.unwrap_or(24).clamp(1, 168)),
        "blocked": memory.blocked(),
        "recent": recent,
    })))
}

/// `GET /auth/v1/manage/captcha/keys`: whether the provider takes the secret that is kept.
#[get("/auth/v1/manage/captcha/keys")]
pub async fn try_keys(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    captcha::try_keys(&svc, &settings.captcha).await.map(Json)
}

/// `DELETE /auth/v1/manage/captcha/blocks/{address}`: lets a blocked address start anew.
#[delete("/auth/v1/manage/captcha/blocks/{address}")]
pub async fn unblock(svc: Svc, ctx: Admin, address: String) -> Result<Status> {
    svc.captcha.memory.unblock(&address);
    audit(&svc.app.db, &ctx, "captcha.unblocked", &address, json!({})).await?;
    Ok(Status::NO_CONTENT)
}
