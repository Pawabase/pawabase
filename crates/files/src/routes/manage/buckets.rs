//! `/storage/v1/manage/buckets`: making, changing and deleting buckets.

use axum::{
    Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use kernel::{Admin, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::{
    buckets::{
        access::record_policy_uses,
        draft::BucketDraft,
        model::{Bucket, COLUMNS},
    },
    objects::names,
    routes::manage::page_bounds,
    state::FilesState,
};

/// Which buckets to list: those with `q` in their name.
#[derive(Deserialize)]
pub struct BucketListQuery {
    #[serde(default)]
    q: String,
    page: Option<i64>,
    per_page: Option<i64>,
}

/// `GET /storage/v1/manage/buckets`: every bucket with its policies, how many files it has and
/// how much they hold.
pub async fn list(
    State(files): FilesState,
    _: Admin,
    Query(query): Query<BucketListQuery>,
) -> Result<Json<Value>> {
    let (page, per_page) = page_bounds(query.page, query.per_page);
    let sql = format!(
        "SELECT {COLUMNS}, count(*) OVER (), (SELECT count(*) FROM \
         files.objects o WHERE o.bucket = b.name), (SELECT \
         coalesce(sum(o.size), 0)::bigint FROM files.objects o WHERE \
         o.bucket = b.name)
        FROM files.buckets b WHERE strpos(name, $1) > 0 ORDER BY \
         name LIMIT $2 OFFSET $3"
    );
    let rows = files
        .app
        .db()
        .await?
        .query(&sql, &[&query.q, &per_page, &((page - 1) * per_page)])
        .await?;
    let data: Vec<Value> = rows
        .iter()
        .map(|r| {
            let mut b = Bucket::from(r).manage();
            b["files"] = json!(r.get::<_, i64>(15));
            b["bytes"] = json!(r.get::<_, i64>(16));
            b
        })
        .collect();
    Ok(Json(json!({
        "data": data,
        "page": page,
        "per_page": per_page,
        "total": rows.first().map_or(0, |r| r.get::<_, i64>(14)),
    })))
}

/// `GET …/buckets/{bucket}`: one bucket, read from the database, so that Studio never shows an
/// old one.
pub async fn show(
    State(files): FilesState,
    _: Admin,
    Path(name): Path<String>,
) -> Result<Json<Value>> {
    files.read_buckets().await?;
    Ok(Json(files.bucket(&name).await?.manage()))
}

/// `POST …/buckets`: makes a bucket. Without policies only secret keys can use it.
pub async fn create(
    State(files): FilesState,
    admin: Admin,
    Json(given): Json<Map<String, Value>>,
) -> Result<(StatusCode, Json<Value>)> {
    let name = given
        .get("name")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    names::check_bucket_name(&name)?;
    let mut draft = BucketDraft::default();
    draft.apply(given)?;
    Ok((
        StatusCode::CREATED,
        files.save(&admin, &name, draft, true).await?,
    ))
}

/// `PATCH …/buckets/{bucket}`: changes what is named and leaves the rest.
pub async fn change(
    State(files): FilesState,
    admin: Admin,
    Path(name): Path<String>,
    Json(given): Json<Map<String, Value>>,
) -> Result<Json<Value>> {
    if given.get("name").is_some_and(|n| *n != json!(name)) {
        return Err(Error::invalid(
            "A bucket keeps its name: addresses of its files have it in them.",
        ));
    }
    files.read_buckets().await?;
    let mut draft = BucketDraft::of(&*files.bucket(&name).await?);
    draft.apply(given)?;
    files.save(&admin, &name, draft, false).await
}

/// `?files=delete` takes the files of a bucket too.
#[derive(Deserialize)]
pub struct DeleteQuery {
    files: Option<String>,
}

/// How many files go in one step, so that no table is held for long.
const DELETE_BATCH: i64 = 1000;

/// `DELETE …/buckets/{bucket}`: a bucket with files in it stays, unless `?files=delete` says
/// they go too. That sends no event for each of them.
pub async fn delete(
    State(files): FilesState,
    admin: Admin,
    Path(name): Path<String>,
    Query(asked): Query<DeleteQuery>,
) -> Result<StatusCode> {
    files.read_buckets().await?;
    files.bucket(&name).await?;
    let mut client = files.app.db().await?;
    let mut gone = 0;
    if asked.files.as_deref() == Some("delete") {
        loop {
            let sql = "WITH gone AS (DELETE FROM files.objects WHERE bucket = $1 AND \
                name IN (SELECT name FROM files.objects WHERE bucket = $1 LIMIT \
                $2 FOR UPDATE) RETURNING blob),
                loose AS (INSERT INTO files.loose (blob, \
                arriving, due) SELECT DISTINCT blob, false, now() + \
                make_interval(secs => $3) FROM gone ON CONFLICT (blob) DO UPDATE \
                SET arriving = false, due = excluded.due) SELECT count(*) FROM gone";
            let n: i64 = client
                .query_one(
                    sql,
                    &[&name, &DELETE_BATCH, &files.limits.linger.as_secs_f64()],
                )
                .await?
                .get(0);
            gone += n;
            if n == 0 {
                break;
            }
        }
    }
    let tx = client.transaction().await?;
    tx.query_opt(
        "SELECT FROM files.buckets WHERE name = $1 FOR UPDATE",
        &[&name],
    )
    .await?;
    if tx
        .query_opt(
            "SELECT FROM files.objects WHERE bucket = $1 LIMIT 1",
            &[&name],
        )
        .await?
        .is_some()
    {
        return Err(Error::conflict(
            "The bucket has files in it. Delete them first, or add ?files=delete.",
        )
        .code("bucket_not_empty"));
    }
    tx.execute("DELETE FROM files.buckets WHERE name = $1", &[&name])
        .await?;
    record_policy_uses(&tx, &name, &Default::default()).await?;
    audit(
        &tx,
        &admin,
        "files.bucket.deleted",
        &name,
        json!({"files": gone}),
    )
    .await?;
    tx.commit().await?;
    drop(client);
    files.read_buckets().await?;
    Ok(StatusCode::NO_CONTENT)
}
