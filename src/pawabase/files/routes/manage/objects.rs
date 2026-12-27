//! `/storage/v1/manage/buckets/{bucket}/objects`: the file browser in Studio.

use std::sync::Arc;

use crate::engine::Json;
use crate::engine::{Admin, Result, policy::Params};
use ax1s_http::{Path, Query, get, routes};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::files::{
    objects::{
        listing::{folders, under},
        model::{self, Object},
    },
    routes::manage::page_bounds,
    state::Files,
};

/// What to show in Studio's file browser. `deep` lists what is in folders too, as does looking
/// for something with `q`.
#[derive(Deserialize)]
pub struct ObjectListQuery {
    #[serde(default)]
    prefix: String,
    #[serde(default)]
    q: String,
    #[serde(default)]
    deep: bool,
    page: Option<i64>,
    per_page: Option<i64>,
}

/// `GET …/buckets/{bucket}/objects`: one folder of a bucket, or everything that matches a
/// search.
#[get("/storage/v1/manage/buckets/{bucket}/objects")]
pub async fn list(
    files: Arc<Files>,
    _: Admin,
    Path(name): Path<String>,
    Query(look): Query<ObjectListQuery>,
) -> Result<Json<Value>> {
    let bucket = files.bucket(&name).await?;
    let (page, per_page) = page_bounds(look.page, look.per_page);
    let prefix = look.prefix.trim_start_matches('/');
    let mut params = Params::default();
    let mut wanted = under(&bucket.name, prefix, &mut params);
    let client = files.app.db().await?;
    let mut within = vec![];
    if !look.q.is_empty() {
        wanted = format!("{wanted} AND strpos(lower(o.name), lower({})) > 0", params.text(look.q));
    } else if !look.deep {
        if page == 1 {
            within = folders(&client, &wanted, prefix, &params).await?;
        }
        wanted =
            format!("{wanted} AND strpos(substr(o.name, {}), '/') = 0", prefix.chars().count() + 1);
    }
    let rows = client
        .query(
            &format!(
                "SELECT {}, count(*) OVER () FROM files.objects o WHERE {wanted} \
                 ORDER BY o.name LIMIT {per_page} OFFSET {}",
                model::COLUMNS,
                (page - 1) * per_page
            ),
            &params.refs(),
        )
        .await?;
    let data: Vec<Value> = rows
        .iter()
        .map(|r| {
            let o = Object::from(r);
            json!({
                "name": o.name,
                "size": o.size,
                "content_type": o.content_type,
                "etag": o.etag,
                "owner_id": o.owner_id,
                "metadata": o.metadata,
                "created_at": o.created_at,
                "updated_at": o.updated_at,
                "url": files.url(&o.bucket, &o.name),
            })
        })
        .collect();
    Ok(Json(json!({
        "data": data,
        "folders": within,
        "page": page,
        "per_page": per_page,
        "total": rows.first().map_or(0, |r| r.get::<_, i64>(10)),
    })))
}
