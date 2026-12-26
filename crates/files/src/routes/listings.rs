//! `/storage/v1/buckets` and `/storage/v1/list`: what is there, as far as the caller may see.

use std::sync::Arc;

use axum::{
    Json,
    extract::{Path, Query, State},
};
use kernel::{
    Ctx, Error, Result,
    policy::{Params, Where},
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    buckets::{access::AccessCheck, model::Action},
    objects::{
        listing::{folders, under},
        model::{COLUMNS, Object},
    },
    state::Files,
};

/// `GET /storage/v1/buckets`: every bucket with what it accepts. Policies are not shown: only
/// managing them does that.
pub async fn visible(State(files): State<Arc<Files>>, _: Ctx) -> Result<Json<Value>> {
    Ok(Json(json!({
        "data": files.buckets().await?.list().iter().map(|b| b.shown()).collect::<Vec<_>>(),
    })))
}

/// Which files to list: those under `prefix`, after `cursor`, at most `limit` of them.
#[derive(Deserialize)]
pub struct ListQuery {
    #[serde(default)]
    prefix: String,
    #[serde(default)]
    cursor: String,
    limit: Option<i64>,
}

/// `GET /storage/v1/list/{bucket}`: every file below the prefix, page by page, and with the
/// first page the folders right below it.
///
/// A page is found by the name after which it starts, so the last page of a million files is as
/// quick as the first.
pub async fn list(
    State(files): State<Arc<Files>>,
    ctx: Ctx,
    Path(bucket): Path<String>,
    Query(asked): Query<ListQuery>,
) -> Result<Json<Value>> {
    let bucket = files.bucket(&bucket).await?;
    let limit = asked.limit.unwrap_or(100).clamp(1, 1000);
    if asked.prefix.len() > 1024
        || asked.cursor.len() > 1024
        || asked.prefix.contains('\0')
        || asked.cursor.contains('\0')
    {
        return Err(Error::invalid(
            "The prefix or the cursor is not one a file could have.",
        ));
    }
    let judge = AccessCheck::new(&files.app, &ctx);
    judge.ever(&bucket, Action::List)?;
    let prefix = asked.prefix.trim_start_matches('/');
    let mut params = Params::default();
    let mut wanted = under(&bucket.name, prefix, &mut params);
    if let Where::If(sql) = judge.sql(&bucket, Action::List, "o", &mut params) {
        wanted = format!("{wanted} AND ({sql})");
    }
    let client = files.app.db().await?;
    let prefixes = if asked.cursor.is_empty() {
        folders(&client, &wanted, prefix, &params).await?
    } else {
        vec![]
    };
    if !asked.cursor.is_empty() {
        wanted = format!("{wanted} AND o.name > {}", params.text(asked.cursor));
    }
    let rows = client
        .query(
            &format!(
                "SELECT {COLUMNS} FROM files.objects o WHERE {wanted} ORDER BY \
                 o.name LIMIT {}",
                limit + 1
            ),
            &params.refs(),
        )
        .await?;
    let found: Vec<Object> = rows.iter().take(limit as usize).map(Object::from).collect();
    let cursor = if rows.len() as i64 > limit {
        found.last().map_or("", |o| &o.name)
    } else {
        ""
    };
    let shown: Vec<Value> = found
        .iter()
        .map(|o| {
            json!({
                "key": o.name,
                "size": o.size,
                "content_type": o.content_type,
                "modified": o.updated_at.timestamp(),
                "etag": o.etag,
                "url": files.url(&o.bucket, &o.name),
            })
        })
        .collect();
    Ok(Json(
        json!({"files": shown, "prefixes": prefixes, "cursor": cursor}),
    ))
}
