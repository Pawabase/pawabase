//! `/storage/v1/object` and `/storage/v1/files`: reading, writing and deleting one file.
//!
//! The two addresses differ only in reading: `files` also takes picture options such as
//! `?width=200`, `object` always gives the bytes as they were stored. Who may do what is decided
//! by the bucket's policies, never here.

use std::collections::HashMap;

use axum::{
    Json,
    body::Body,
    extract::{Path, Query, Request, State},
    http::{HeaderMap, Method, StatusCode, header},
    response::Response,
};
use kernel::{Ctx, Open, Result};
use serde::Deserialize;
use serde_json::Value;

use crate::{
    buckets::{access::AccessCheck, model::Action},
    delivery::headers::{CachePolicy, Delivery},
    objects::{
        model::{ChangedBy, file_not_found},
        names,
    },
    pictures::transform::Transform,
    state::{Files, FilesState},
    uploads::{
        receive::{header_text, metadata_header},
        rules::Upload,
    },
};

/// `{bucket}/{key}` as every address of a file has it. The key may contain slashes.
pub type FilePath = Path<(String, String)>;

/// `?download`: whether the browser saves the file, and as what.
#[derive(Deserialize)]
pub struct DownloadQuery {
    pub download: Option<String>,
}

/// What `?download` means: `None` shows the file, an empty text saves it under its own name, and
/// any other text is the name to save it under.
pub fn download_name(asked: Option<String>) -> Option<String> {
    asked
        .filter(|d| !matches!(d.as_str(), "0" | "false"))
        .map(|d| {
            if matches!(d.as_str(), "1" | "true") {
                String::new()
            } else {
                d
            }
        })
}

/// `GET /storage/v1/object/{bucket}/{key}`: the file as it was stored. Works without a key when
/// the bucket is public.
pub async fn read(
    State(files): FilesState,
    ctx: Open,
    Path((bucket, key)): FilePath,
    Query(asked): Query<DownloadQuery>,
    method: Method,
    headers: HeaderMap,
) -> Result<Response> {
    files
        .send(&ctx, &bucket, &key, asked, None, method, &headers)
        .await
}

/// `GET /storage/v1/files/{bucket}/{key}`: the same, and pictures in another size:
/// `?width=200&format=auto`.
pub async fn read_transformed(
    State(files): FilesState,
    ctx: Open,
    Path((bucket, key)): FilePath,
    Query(mut query): Query<HashMap<String, String>>,
    method: Method,
    headers: HeaderMap,
) -> Result<Response> {
    let wish = Transform::read(&query)?;
    files
        .send(
            &ctx,
            &bucket,
            &key,
            DownloadQuery {
                download: query.remove("download"),
            },
            wish,
            method,
            &headers,
        )
        .await
}

impl Files {
    /// What both ways of reading share: may the caller see it, how long may it be kept, and is
    /// it to be changed first.
    #[allow(clippy::too_many_arguments)]
    pub(crate) async fn send(
        &self,
        ctx: &Ctx,
        bucket: &str,
        key: &str,
        asked: DownloadQuery,
        wish: Option<Transform>,
        method: Method,
        headers: &HeaderMap,
    ) -> Result<Response> {
        let bucket = self.bucket(bucket).await?;
        let object = self
            .seen(
                &AccessCheck::new(&self.app, ctx),
                &bucket,
                key,
                Action::Read,
            )
            .await?;
        let cache = if bucket.public {
            CachePolicy::Public(bucket.cache_seconds)
        } else {
            CachePolicy::Private(bucket.cache_seconds)
        };
        let how = Delivery {
            head: method == Method::HEAD,
            save: download_name(asked.download),
            cache,
        };
        match wish {
            Some(wish) => self.picture(&bucket, &object, wish, how, headers).await,
            None => self.serve(&object, how, headers).await,
        }
    }
}

/// `PUT` or `POST /storage/v1/object/{bucket}/{key}`: takes a file, as the body or as the one
/// file of a form.
///
/// The policy is asked up to three times: before the bytes when it does not depend on them, once
/// they are here, and again inside the transaction that gives the file its name, because the
/// file in that place may have changed meanwhile.
pub async fn put(
    State(files): FilesState,
    ctx: Ctx,
    Path((bucket, key)): FilePath,
    request: Request<Body>,
) -> Result<(StatusCode, Json<Value>)> {
    names::check_file_name(&key)?;
    let bucket = files.bucket(&bucket).await?;
    let judge = AccessCheck::new(&files.app, &ctx);
    judge.ever_write(&bucket)?;
    let upload = Upload {
        most: bucket.most(),
        only: None,
        metadata: metadata_header(request.headers())?,
        only_new: header_text(request.headers(), header::IF_NONE_MATCH).as_deref() == Some("*"),
        owner: ctx.caller.as_ref().map(|c| c.id.clone()),
        by: ChangedBy::of(&ctx),
        allowed: Box::new(|new, old| {
            judge.may_write(&bucket, &new.record(), old.map(|o| o.record()).as_ref())
        }),
        bucket: &bucket,
        key: &key,
    };
    // what cannot depend on the bytes is refused before they are sent
    if !judge.writing_looks_at(&bucket, &["size", "content_type"]) {
        upload.check(&files, None).await?;
    }
    let object = files.take(upload, request).await?;
    Ok((StatusCode::CREATED, Json(object.stored(&files))))
}

/// `DELETE /storage/v1/object/{bucket}/{key}`: the row goes now, its bytes a little later, for
/// those still reading them.
pub async fn delete(
    State(files): FilesState,
    ctx: Ctx,
    Path((bucket, key)): FilePath,
) -> Result<StatusCode> {
    names::check_file_name(&key)?;
    let bucket = files.bucket(&bucket).await?;
    let judge = AccessCheck::new(&files.app, &ctx);
    judge.ever(&bucket, Action::Delete)?;
    let mut client = files.app.db().await?;
    let tx = client.transaction().await?;
    let object = files
        .find(&tx, &bucket.name, &key, "FOR UPDATE")
        .await?
        .filter(|o| judge.may(&bucket, Action::Delete, &o.record()))
        .ok_or_else(file_not_found)?;
    files.remove(&tx, &object, &ChangedBy::of(&ctx)).await?;
    files.let_go(&tx, &object.blob).await?;
    tx.commit().await?;
    files.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
