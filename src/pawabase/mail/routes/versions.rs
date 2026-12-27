//! Earlier versions of templates.

use crate::engine::Json;
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{get, post};
use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use serde_json::{Value, json};

use crate::mail::templates::{ROW, find, gone, note, old};

/// `GET /mail/v1/manage/mail-templates/{name}/versions`: newest first, without their designs, which
/// are large.
#[get("/mail/v1/manage/mail-templates/{name}/versions")]
pub async fn versions(app: Arc<App>, _: Admin, name: String) -> Result<Json<Value>> {
    let db = &app.db;
    find(db, &name).await?;
    let rows: Vec<Value> = db
        .values(sql!(
            "SELECT to_jsonb(v) - 'design' \
                || jsonb_build_object('template', t.name, 'has_design', v.design IS NOT NULL) \
                FROM mail.versions v JOIN mail.templates t ON t.id = v.template \
                WHERE t.name = {name} ORDER BY number DESC LIMIT 500"
        ))
        .await?;
    Ok(Json(json!({"data": rows})))
}

/// `GET /mail/v1/manage/mail-templates/{name}/versions/{number}`: one version with everything in
/// it.
#[get("/mail/v1/manage/mail-templates/{name}/versions/{number}")]
pub async fn version(app: Arc<App>, _: Admin, name: String, number: i32) -> Result<Json<Value>> {
    Ok(Json(old(&app.db, &name, number).await?))
}

/// `POST /mail/v1/manage/mail-templates/{name}/versions/{number}/restore`: an older version becomes
/// the draft. Nothing that is sent changes until it is published.
#[post("/mail/v1/manage/mail-templates/{name}/versions/{number}/restore")]
pub async fn restore(app: Arc<App>, ctx: Admin, name: String, number: i32) -> Result<Json<Value>> {
    let db = &app.db;
    let version_row = old(db, &name, number).await?;
    let draft = json!({
        "subject": version_row["subject"],
        "preheader": version_row["preheader"],
        "html": version_row["html"],
        "text": version_row["text"],
        "design": version_row["design"],
        "saved_at": chrono::Utc::now(),
        "restored_from": number,
    });
    let made = db
        .maybe::<Record>(Sql::numbered(
            format!(
                "UPDATE mail.templates t SET draft = $2, updated_at = now() \
                    WHERE name = $1 RETURNING {ROW}"
            ),
            &[&name, &draft],
        ))
        .await?
        .ok_or_else(|| gone(&name))?;
    note(db, &ctx, "restored", &name, json!({"version": number})).await?;
    Ok(Json(made.get(0)))
}
