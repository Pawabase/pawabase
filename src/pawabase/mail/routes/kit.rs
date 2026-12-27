//! The kit templates share: brand, palettes, blocks and folders.

use crate::engine::Json;
use ax1s_db::{Record, Sql};
use ax1s_http::{get, put};
use std::sync::Arc;

use crate::engine::{Admin, App, Result, app::audit};
use serde_json::{Value, json};

use crate::mail::templates::{KIT, Kit};

/// `GET /mail/v1/manage/mail/kit`: an empty kit when none was saved.
#[get("/mail/v1/manage/mail/kit")]
pub async fn kit(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    Ok(Json(
        app.db
            .maybe::<Record>(Sql::raw(format!("SELECT {KIT} FROM mail.kit k")))
            .await?
            .map_or_else(
                || json!({"brand": {}, "palettes": [], "blocks": [], "folders": []}),
                |r| r.get(0),
            ),
    ))
}

/// `PUT /mail/v1/manage/mail/kit`: replaces it.
#[put("/mail/v1/manage/mail/kit")]
pub async fn save_kit(app: Arc<App>, ctx: Admin, Json(kit): Json<Kit>) -> Result<Json<Value>> {
    let db = &app.db;
    let made = db
        .one::<Record>(Sql::numbered(
            format!(
                "INSERT INTO mail.kit AS k (brand, palettes, blocks, folders) \
                    VALUES ($1, $2, $3, $4) ON CONFLICT (one) \
                    DO UPDATE SET brand = excluded.brand, palettes = excluded.palettes, \
                    blocks = excluded.blocks, folders = excluded.folders, updated_at = now() \
                    RETURNING {KIT}"
            ),
            &[&kit.brand, &kit.palettes, &kit.blocks, &kit.folders],
        ))
        .await?;
    audit(db, &ctx, "mail.kit.updated", "mail kit", json!({})).await?;
    Ok(Json(made.get(0)))
}
