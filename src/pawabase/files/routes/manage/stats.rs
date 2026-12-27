//! `/storage/v1/manage/stats`: how much each bucket holds.

use ax1s_db::{Record, sql};
use std::sync::Arc;

use crate::engine::Json;
use ax1s_http::get;
use std::sync::atomic::Ordering;

use crate::engine::{Admin, Result};
use serde_json::{Value, json};

use crate::files::state::Files;

/// `GET /storage/v1/manage/stats`: totals, and the 200 largest buckets.
#[get("/storage/v1/manage/stats")]
pub async fn show(files: Arc<Files>, _: Admin) -> Result<Json<Value>> {
    let rows = files
        .app
        .db
        .all::<Record>(sql!(
            "SELECT b.name, count(o.name), coalesce(sum(o.size), 0)::bigint \
             FROM files.buckets b LEFT JOIN files.objects o ON o.bucket = \
             b.name GROUP BY b.name ORDER BY 3 DESC, 1"
        ))
        .await?;
    let (count, bytes) =
        rows.iter().fold((0, 0), |(c, b), r| (c + r.get::<_, i64>(1), b + r.get::<_, i64>(2)));
    let buckets: Vec<Value> = rows
        .iter()
        .take(200)
        .map(|r| {
            json!({
                "name": r.get::<_, String>(0),
                "count": r.get::<_, i64>(1),
                "bytes": r.get::<_, i64>(2),
            })
        })
        .collect();
    Ok(Json(json!({
        "count": count,
        "bytes": bytes,
        "buckets": buckets,
        "uploads_refused": files.refused.load(Ordering::Relaxed),
    })))
}
