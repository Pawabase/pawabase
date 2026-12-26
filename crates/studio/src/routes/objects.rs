//! Files as bytes: showing one, putting one in a bucket, and people's pictures. They stream through and are never held whole in memory.

use std::sync::Arc;

use axum::body::Body;
use axum::extract::{Path, RawQuery, State};
use axum::http::{HeaderMap, Method, header};
use axum::response::{IntoResponse, Response};
use kernel::{Admin, App, Error, Result};
use serde_json::json;

use crate::client::Studio;
use crate::files::{BUCKETS, key};
use crate::request::encode;

/// A file as Studio, for a preview or a download; pictures in another size with the same query as the project's own address.
pub async fn show(
    State(app): State<Arc<App>>,
    ctx: Admin,
    method: Method,
    Path((name, at)): Path<(String, String)>,
    RawQuery(query): RawQuery,
    headers: HeaderMap,
) -> Result<Response> {
    let query: String = query
        .unwrap_or_default()
        .split('&')
        .filter(|p| {
            !p.is_empty()
                && !["apikey=", "token=", "access_token="]
                    .iter()
                    .any(|own| p.starts_with(own))
        })
        .collect::<Vec<_>>()
        .join("&");
    let mut answer = Studio { app, ctx: ctx.0 }
        .send(
            method,
            &format!(
                "/storage/v1/files/{}/{}{}{query}",
                encode(&name),
                key(&at),
                if query.is_empty() { "" } else { "?" }
            ),
            headers,
            Body::empty(),
        )
        .await?;
    answer.headers_mut().insert(
        header::CACHE_CONTROL,
        "private, no-cache".parse().map_err(Error::internal)?,
    );
    Ok(answer)
}

/// Puts a file in a bucket, as the storage part takes it: its limits and policies are the ones that count.
pub async fn put(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path((name, at)): Path<(String, String)>,
    headers: HeaderMap,
    body: Body,
) -> Result<Response> {
    Studio { app, ctx: ctx.0 }
        .send(
            Method::PUT,
            &format!("/storage/v1/object/{}/{}", encode(&name), key(&at)),
            only(headers),
            body,
        )
        .await
}

/// Of the browser's headers, only what says what the file is. The rest is between the browser and Studio.
fn only(headers: HeaderMap) -> HeaderMap {
    headers
        .into_iter()
        .filter_map(|(n, v)| {
            n.filter(|n| [header::CONTENT_TYPE, header::CONTENT_LENGTH].contains(n))
                .map(|n| (n, v))
        })
        .collect()
}
/// A person's picture: kept in a public bucket of its own, and written down with the person.
pub async fn avatar(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(user): Path<String>,
    headers: HeaderMap,
    body: Body,
) -> Result<Response> {
    const BUCKET: &str = "avatars";
    let studio = Studio { app, ctx: ctx.0 };
    let kind = headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or_default();
    let end = match kind {
        "image/png" => "png",
        "image/jpeg" => "jpg",
        "image/webp" => "webp",
        "image/gif" => "gif",
        _ => return Err(Error::invalid("A picture is a PNG, JPEG, WebP or GIF.")),
    };
    if studio
        .db()
        .await?
        .query_opt("SELECT 1 FROM auth.users WHERE id = $1", &[&user])
        .await?
        .is_none()
    {
        return Err(Error::not_found("There is no such user."));
    }
    if studio
        .db()
        .await?
        .query_opt("SELECT 1 FROM files.buckets WHERE name = $1", &[&BUCKET])
        .await?
        .is_none()
    {
        studio
            .ask(
                "POST",
                BUCKETS,
                Some(json!({
                    "name": BUCKET,
                    "public": true,
                    "types": ["image/*"],
                    "max_size": 5 << 20,
                    "description": "Pictures of people"
                })),
            )
            .await?;
    }
    let at = format!("{user}/{}.{end}", kernel::id());
    let answer = studio
        .send(
            Method::PUT,
            &format!("/storage/v1/object/{BUCKET}/{at}"),
            only(headers),
            body,
        )
        .await?;
    if !answer.status().is_success() {
        return Ok(answer);
    }
    let url = format!("{}/storage/v1/files/{BUCKET}/{at}", studio.url());
    studio
        .db()
        .await?
        .execute(
            "UPDATE auth.users SET avatar_url = $2, updated_at = now() WHERE id = $1",
            &[&user, &url],
        )
        .await?;
    Ok(axum::Json(json!({"avatar_url": url})).into_response())
}
