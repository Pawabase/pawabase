//! Share links: `/storage/v1/share` for whoever has one, and the managing of them for Studio and
//! secret keys.
//!
//! Unlike a signed link, a share is written down. It can therefore be ended before its time and
//! its visits are counted. Only a hash of its secret is kept, so a copy of the database opens no
//! file.

use axum::{
    Json,
    extract::{Path, Query, State},
    http::{HeaderMap, Method, StatusCode, header},
    response::Response,
};
use chrono::{DateTime, Utc};
use kernel::{
    Admin, Error, Result,
    app::audit,
    crypto::{sha256, word},
};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::Row;

use crate::{
    delivery::headers::{CachePolicy, Delivery},
    objects::{model::file_not_found, names},
    routes::objects::{DownloadQuery, download_name},
    state::FilesState,
};

/// What [`describe`] reads, in this order.
pub(crate) const COLUMNS: &str = "id, bucket, name, permissions, label, created_by, created_at, \
    expires_at, revoked_at, hits, last_used_at";

/// A share as Studio shows it. Its status is worked out from its dates, so nothing has to run
/// when one expires.
fn describe(row: &Row) -> Value {
    let (expires, revoked): (DateTime<Utc>, Option<DateTime<Utc>>) = (row.get(7), row.get(8));
    let status = if revoked.is_some() {
        "revoked"
    } else if expires <= Utc::now() {
        "expired"
    } else {
        "active"
    };
    json!({
        "id": row.get::<_, String>(0),
        "bucket": row.get::<_, String>(1),
        "key": row.get::<_, String>(2),
        "permissions": row.get::<_, String>(3),
        "label": row.get::<_, String>(4),
        "created_by": row.get::<_, Option<String>>(5),
        "created_at": row.get::<_, DateTime<Utc>>(6),
        "expires_at": expires,
        "revoked_at": revoked,
        "status": status,
        "hits": row.get::<_, i64>(9),
        "last_used_at": row.get::<_, Option<DateTime<Utc>>>(10),
    })
}

/// A share to make: for which file, for how long, and whether it may be viewed, downloaded or
/// both.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ShareRequest {
    key: String,
    expires_in: Option<i64>,
    permissions: Option<String>,
    #[serde(default)]
    label: String,
}

/// `POST …/shares`: makes a share link. Its secret is in this answer and never shown again.
pub async fn create(
    State(files): FilesState,
    admin: Admin,
    Path(bucket): Path<String>,
    Json(wish): Json<ShareRequest>,
) -> Result<(StatusCode, Json<Value>)> {
    names::check_file_name(&wish.key)?;
    let (lasts, permissions) = (
        wish.expires_in.unwrap_or(3600),
        wish.permissions.unwrap_or_else(|| "both".into()),
    );
    if !(60..=31_536_000).contains(&lasts) {
        return Err(Error::invalid("A share link works for a minute to a year."));
    }
    if !matches!(permissions.as_str(), "view" | "download" | "both") {
        return Err(Error::invalid("\"permissions\" is view, download or both."));
    }
    if wish.label.len() > 200 {
        return Err(Error::invalid("The label is too long."));
    }
    let mut client = files.app.db().await?;
    let tx = client.transaction().await?;
    if files
        .find(&tx, &bucket, &wish.key, "FOR SHARE")
        .await?
        .is_none()
    {
        return Err(file_not_found());
    }
    let (id, token) = (kernel::id(), format!("pbs_{}", word(32)));
    let sql = format!(
        "INSERT INTO files.shares (id, bucket, name, hash, permissions, \
         label, created_by, expires_at) VALUES ($1, $2, $3, $4, $5, $6, \
         $7, now() + make_interval(secs => $8)) RETURNING {COLUMNS}"
    );
    let row = tx
        .query_one(
            &sql,
            &[
                &id,
                &bucket,
                &wish.key,
                &sha256(&token),
                &permissions,
                &wish.label,
                &admin.actor(),
                &(lasts as f64),
            ],
        )
        .await?;
    audit(
        &tx,
        &admin,
        "files.share.created",
        &format!("{bucket}/{}", wish.key),
        json!({"share": id, "permissions": permissions, "expires_in": lasts}),
    )
    .await?;
    tx.commit().await?;
    let mut made = describe(&row);
    made["url"] = json!(format!(
        "{}/storage/v1/share/{token}",
        files.app.settings.public_url
    ));
    made["token"] = json!(token);
    Ok((StatusCode::CREATED, Json(made)))
}

/// Which shares to list, of one file or of the whole bucket.
#[derive(Deserialize)]
pub struct ShareListQuery {
    key: Option<String>,
    page: Option<i64>,
    per_page: Option<i64>,
}

/// `GET …/shares`: the newest first, ended ones included.
pub async fn list(
    State(files): FilesState,
    _: Admin,
    Path(bucket): Path<String>,
    Query(query): Query<ShareListQuery>,
) -> Result<Json<Value>> {
    files.bucket(&bucket).await?;
    let (page, per_page) = (
        query.page.unwrap_or(1).clamp(1, 1_000_000),
        query.per_page.unwrap_or(50).clamp(1, 200),
    );
    let sql = format!(
        "SELECT {COLUMNS}, count(*) OVER () FROM files.shares WHERE \
         bucket = $1 AND ($2::text IS NULL OR name = $2) ORDER BY \
         created_at DESC, id DESC LIMIT $3 OFFSET $4"
    );
    let rows = files
        .app
        .db()
        .await?
        .query(
            &sql,
            &[&bucket, &query.key, &per_page, &((page - 1) * per_page)],
        )
        .await?;
    Ok(Json(json!({
        "data": rows.iter().map(describe).collect::<Vec<_>>(),
        "page": page,
        "per_page": per_page,
        "total": rows.first().map_or(0, |r| r.get::<_, i64>(11)),
    })))
}

/// `DELETE …/shares/{id}`: ends a share now. Ending it twice is no error.
pub async fn revoke(
    State(files): FilesState,
    admin: Admin,
    Path((bucket, id)): Path<(String, String)>,
) -> Result<StatusCode> {
    let mut client = files.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            "UPDATE files.shares SET revoked_at = coalesce(revoked_at, \
             now()) WHERE bucket = $1 AND id = $2 RETURNING name",
            &[&bucket, &id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such share link."))?;
    audit(
        &tx,
        &admin,
        "files.share.ended",
        &format!("{bucket}/{}", row.get::<_, String>(0)),
        json!({"share": id}),
    )
    .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

/// `GET /storage/v1/share/{token}`: gives the file to whoever has the link, and counts the
/// visit.
pub async fn open(
    State(files): FilesState,
    Path(token): Path<String>,
    Query(asked): Query<DownloadQuery>,
    method: Method,
    headers: HeaderMap,
) -> Result<Response> {
    let client = files.app.db().await?;
    let row = client
        .query_opt(
            &format!("SELECT {COLUMNS} FROM files.shares WHERE hash = $1"),
            &[&sha256(&token)],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such link."))?;
    let share = describe(&row);
    if share["status"] != "active" {
        return Err(Error::new(
            StatusCode::GONE,
            "link_ended",
            "This link does not work any more.",
        ));
    }
    let mut save = download_name(asked.download);
    match share["permissions"].as_str() {
        Some("view") if save.is_some() => {
            return Err(Error::forbidden("This link is for viewing only."));
        }
        Some("download") if save.is_none() => save = Some(String::new()),
        _ => {}
    }
    let object = files
        .find(
            &client,
            &row.get::<_, String>(1),
            &row.get::<_, String>(2),
            "",
        )
        .await?
        .ok_or_else(file_not_found)?;
    // a film is read in many parts; the first of them is someone opening it
    let first = headers
        .get(header::RANGE)
        .and_then(|r| r.to_str().ok())
        .is_none_or(|r| r.trim().starts_with("bytes=0-"));
    if method == Method::GET && first {
        client
            .execute(
                "UPDATE files.shares SET hits = hits + 1, last_used_at = now() \
                 WHERE id = $1",
                &[&row.get::<_, String>(0)],
            )
            .await?;
    }
    drop(client);
    files
        .serve(
            &object,
            Delivery {
                head: method == Method::HEAD,
                save,
                cache: CachePolicy::Never,
            },
            &headers,
        )
        .await
}
