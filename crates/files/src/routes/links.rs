//! Signed links: `/storage/v1/sign` makes one, `/storage/v1/signed` uses it,
//! `/storage/v1/complete` finishes an upload that went straight to the store.
//!
//! Making a link needs a key and the bucket's policy. Using one needs neither: the link itself
//! is the permission, see [`crate::links::grant`].

use std::time::Duration;

use axum::{
    Json,
    body::Body,
    extract::{Path, Query, Request, State},
    http::{HeaderMap, Method, StatusCode, header},
    response::Response,
};
use chrono::Utc;
use kernel::{Ctx, Error, Open, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    buckets::{access::AccessCheck, model::Action},
    delivery::headers::{CachePolicy, Delivery, disposition},
    links::{
        COMPLETE, LONGEST_DIRECT_SECONDS, LONGEST_SECONDS, READ, WRITE, grant::Grant, no_direct,
    },
    objects::{model::file_not_found, names, sniff},
    routes::objects::{FilePath, download_name},
    state::FilesState,
    store::Direct,
    uploads::rules::Arrived,
};

/// What the link should allow. `direct` gives an address at the S3 store itself, so that a large
/// file does not pass through here.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SignRequest {
    #[serde(default = "read")]
    pub(crate) method: String,
    pub(crate) expires_in: Option<i64>,
    pub(crate) content_type: Option<String>,
    pub(crate) max_bytes: Option<i64>,
    #[serde(default)]
    pub(crate) direct: bool,
    pub(crate) size: Option<i64>,
    pub(crate) download: Option<String>,
}

/// The method of a link that names none. Named in the `serde` attribute above.
fn read() -> String {
    READ.into()
}

/// `POST /storage/v1/sign/{bucket}/{key}`: makes a link for reading or sending one file.
///
/// The caller must be allowed to do the thing itself. A link never gives more than its maker
/// has.
pub async fn sign(
    State(files): FilesState,
    ctx: Ctx,
    Path((bucket, name)): FilePath,
    Json(wish): Json<SignRequest>,
) -> Result<Json<Value>> {
    names::check_file_name(&name)?;
    let lasts = wish.expires_in.unwrap_or(300);
    if !(1..=LONGEST_SECONDS).contains(&lasts) {
        return Err(Error::invalid("A link works for a second to 7 days."));
    }
    if wish.direct && lasts > LONGEST_DIRECT_SECONDS {
        return Err(Error::invalid(
            "A link straight to the store works for an hour at most.",
        ));
    }
    let bucket = files.bucket(&bucket).await?;
    let judge = AccessCheck::new(&files.app, &ctx);
    let until = Utc::now().timestamp() + lasts;
    match wish.method.to_ascii_uppercase().as_str() {
        READ => {
            let object = files.seen(&judge, &bucket, &name, Action::Read).await?;
            let url = if wish.direct {
                let what = Direct::Get {
                    content_type: &object.content_type,
                    disposition: &disposition(
                        &object.content_type,
                        &object.name,
                        wish.download.as_deref(),
                    ),
                };
                files
                    .store
                    .direct(&object.blob, what, Duration::from_secs(lasts as u64))
                    .ok_or_else(no_direct)?
            } else {
                files.link(
                    "signed",
                    &bucket.name,
                    &name,
                    &files.token(
                        READ,
                        &bucket.name,
                        &name,
                        &Grant {
                            e: until,
                            ..Grant::default()
                        },
                    ),
                )
            };
            Ok(Json(
                json!({"url": url, "expires_at": until, "method": READ}),
            ))
        }
        WRITE => files
            .sign_upload(&ctx, &judge, &bucket, &name, wish, until, lasts)
            .await
            .map(Json),
        _ => Err(Error::invalid("A link is for GET or PUT.")),
    }
}

/// What the address of a link carries.
#[derive(Deserialize)]
pub struct LinkQuery {
    #[serde(default)]
    token: String,
    download: Option<String>,
}

/// `GET /storage/v1/signed/{bucket}/{key}`: reads a file with a link.
pub async fn open(
    State(files): FilesState,
    Path((bucket, name)): FilePath,
    Query(asked): Query<LinkQuery>,
    method: Method,
    headers: HeaderMap,
) -> Result<Response> {
    files.granted(READ, &bucket, &name, &asked.token)?;
    let object = files
        .find(&files.app.db().await?, &bucket, &name, "")
        .await?
        .ok_or_else(file_not_found)?;
    files
        .serve(
            &object,
            Delivery {
                head: method == Method::HEAD,
                save: download_name(asked.download),
                cache: CachePolicy::Private(0),
            },
            &headers,
        )
        .await
}

/// `PUT /storage/v1/signed/{bucket}/{key}`: sends a file with a link.
pub async fn put(
    State(files): FilesState,
    ctx: Open,
    Path((bucket, name)): FilePath,
    Query(asked): Query<LinkQuery>,
    request: Request<Body>,
) -> Result<(StatusCode, Json<Value>)> {
    let grant = files.granted(WRITE, &bucket, &name, &asked.token)?;
    let bucket = files.bucket(&bucket).await?;
    let upload = files.granted_upload(&grant, &bucket, &name, &ctx);
    upload.check(&files, None).await?;
    // what the link says it is, unless the sender says otherwise: then it is told
    let mut request = request;
    if !request.headers().contains_key(header::CONTENT_TYPE)
        && let Some(kind) = grant.t.as_deref().and_then(|t| t.parse().ok())
    {
        request.headers_mut().insert(header::CONTENT_TYPE, kind);
    }
    Ok((
        StatusCode::CREATED,
        Json(files.take(upload, request).await?.stored(&files)),
    ))
}

/// `POST /storage/v1/complete/{bucket}/{key}`: the file went straight to the store. Looks at
/// what is there, and gives it its name.
///
/// Nothing the sender said is believed: size and type are read from the store.
pub async fn complete(
    State(files): FilesState,
    ctx: Open,
    Path((bucket, name)): FilePath,
    Query(asked): Query<LinkQuery>,
) -> Result<(StatusCode, Json<Value>)> {
    let grant = files.granted(COMPLETE, &bucket, &name, &asked.token)?;
    let bucket = files.bucket(&bucket).await?;
    let (Some(sent), Some(size)) = (&grant.b, grant.m) else {
        return Err(Error::invalid("This link has no upload to complete."));
    };
    let upload = files.granted_upload(&grant, &bucket, &name, &ctx);
    upload.check(&files, None).await?;
    let missing = || {
        Error::conflict(
            "The file is not in the store yet. Send it to the first address, \
             then come back.",
        )
        .code("not_uploaded")
    };
    if files
        .app
        .db()
        .await?
        .query_opt("SELECT FROM files.loose WHERE blob = $1", &[sent])
        .await?
        .is_none()
    {
        return Err(missing());
    }
    // whoever has the first address can still write there: the file is what is in this copy,
    // which only we can write
    let mut arriving = files.arriving(Duration::from_secs(3600)).await?;
    if !files.store.copy(sent, &arriving.blob).await? {
        return Err(missing());
    }
    if files.store.size(&arriving.blob).await? != Some(size as u64) {
        return Err(Error::invalid(
            "The file in the store does not have the size it was announced with.",
        )
        .code("wrong_size"));
    }
    let mut head = Vec::new();
    let mut bytes = files
        .store
        .get(
            &arriving.blob,
            0,
            (size as u64).min(sniff::HEAD_BYTES as u64) - 1,
        )
        .await?
        .ok_or_else(missing)?;
    while let Some(part) = futures::StreamExt::next(&mut bytes).await {
        head.extend_from_slice(&part.map_err(Error::internal)?);
    }
    let content_type = sniff::settle_type(grant.t.as_deref().unwrap_or_default(), &head);
    bucket.accepts(&content_type, size)?;
    upload.typed(&content_type)?;
    let arrived = Arrived {
        etag: kernel::crypto::sha256(&arriving.blob)[..32].to_owned(),
        blob: arriving.blob.clone(),
        size,
        content_type,
    };
    let object = files.settle(&upload, &mut arriving, &arrived).await?;
    Ok((StatusCode::CREATED, Json(object.stored(&files))))
}
