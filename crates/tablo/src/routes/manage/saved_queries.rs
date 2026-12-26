//! `/rest/v1/manage/sql/saved`: the queries people keep in the SQL editor.

use std::{collections::HashMap, sync::Arc};

use axum::{
    Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use chrono::{DateTime, Utc};
use kernel::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

/// `GET /sql/saved`: the last 200, by their name.
pub async fn saved(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(query): Query<HashMap<String, String>>,
) -> Result<Json<Value>> {
    let rows = app
        .db()
        .await?
        .query(
            "SELECT id, name, sql, updated_at FROM tablo.saved_queries WHERE \
             $1 = '' OR position(lower($1) in lower(name)) > 0 ORDER BY \
             updated_at DESC LIMIT 200",
            &[&query.get("q").cloned().unwrap_or_default()],
        )
        .await?;
    Ok(Json(json!({
        "data": rows.iter().map(|r| json!({
            "id": r.get::<_, String>(0),
            "name": r.get::<_, String>(1),
            "sql": r.get::<_, String>(2),
            "updated_at": r.get::<_, DateTime<Utc>>(3),
        })).collect::<Vec<_>>(),
    })))
}

/// A query to keep. With an `id` it takes the place of that one.
#[derive(Deserialize)]
pub struct SavedQueryRequest {
    id: Option<String>,
    name: String,
    sql: String,
}

/// `POST /sql/saved`: keeps a query.
pub async fn save(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(body): Json<SavedQueryRequest>,
) -> Result<Json<Value>> {
    if body.name.trim().is_empty() || body.name.len() > 200 || body.sql.len() > 200_000 {
        return Err(Error::invalid(
            "A saved query needs a name of up to 200 letters.",
        ));
    }
    let id = body.id.unwrap_or_else(kernel::id);
    let row = app
        .db()
        .await?
        .query_one(
            "INSERT INTO tablo.saved_queries (id, name, sql, created_by) \
             VALUES ($1, $2, $3, $4) ON CONFLICT (id) DO UPDATE SET name = \
             excluded.name, sql = excluded.sql, updated_at = now() RETURNING \
             updated_at",
            &[&id, &body.name.trim(), &body.sql, &ctx.actor()],
        )
        .await?;
    Ok(Json(json!({
        "id": id,
        "name": body.name.trim(),
        "sql": body.sql,
        "updated_at": row.get::<_, DateTime<Utc>>(0),
    })))
}

/// `DELETE /sql/saved/{id}`: forgets a query.
pub async fn forget(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(id): Path<String>,
) -> Result<StatusCode> {
    if app
        .db()
        .await?
        .execute("DELETE FROM tablo.saved_queries WHERE id = $1", &[&id])
        .await?
        == 0
    {
        return Err(Error::not_found("There is no such query."));
    }
    Ok(StatusCode::NO_CONTENT)
}
