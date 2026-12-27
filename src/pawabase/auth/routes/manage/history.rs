//! What happened to accounts.

use crate::engine::Json;
use crate::engine::{Admin, Result};
use ax1s_db::{Record, Sql};
use ax1s_http::{Query, get, routes};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    routes::manage::list::listed,
    service::{Paging, Svc},
};

/// What the list can be narrowed down to.
#[derive(Deserialize)]
pub struct FindHistory {
    user: Option<String>,
    kind: Option<String>,
    success: Option<bool>,
    #[serde(flatten)]
    paging: Paging,
}

/// `GET /auth/v1/manage/history`: a page of it, newest first.
#[get("/auth/v1/manage/history")]
pub async fn history(svc: Svc, _: Admin, Query(find): Query<FindHistory>) -> Result<Json<Value>> {
    let (page, per_page) = find.paging.read();
    let which = "WHERE ($1::text IS NULL OR user_id = $1 OR lower(email) = lower($1)) \
        AND ($2::text IS NULL OR kind = $2) \
        AND ($3::bool IS NULL OR success = $3)";
    let db = &svc.app.db;
    let total: i64 = db
        .value(Sql::numbered(
            format!("SELECT count(*) FROM auth.history {which}"),
            &[&find.user, &find.kind, &find.success],
        ))
        .await?;
    let rows = db
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT id, user_id, email, kind, method, success, reason, ip, user_agent, at \
                    FROM auth.history {which} ORDER BY id DESC \
                    LIMIT $4 OFFSET $5"
            ),
            &[&find.user, &find.kind, &find.success, &per_page, &((page - 1) * per_page)],
        ))
        .await?;
    Ok(listed(
        rows.iter()
            .map(|row| {
                json!({
                    "id": row.get::<_, i64>(0),
                    "user_id": row.get::<_, Option<String>>(1),
                    "email": row.get::<_, Option<String>>(2),
                    "kind": row.get::<_, String>(3),
                    "method": row.get::<_, String>(4),
                    "success": row.get::<_, bool>(5),
                    "reason": row.get::<_, Option<String>>(6),
                    "ip": row.get::<_, Option<String>>(7),
                    "user_agent": row.get::<_, Option<String>>(8),
                    "at": row.get::<_, DateTime<Utc>>(9),
                })
            })
            .collect(),
        page,
        per_page,
        total,
    ))
}
