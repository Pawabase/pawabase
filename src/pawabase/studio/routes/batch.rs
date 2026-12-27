//! Many questions in one request. A page opens with a dozen of them; one request is one check of who asks, and one round trip.

use ax1s_http::{Body, Query, Response, Status, header, post};
use crate::engine::{Json};
use std::sync::Arc;

use crate::engine::{Admin, App, Error, Result};
use futures::StreamExt;
use futures::stream::FuturesUnordered;
use serde::Deserialize;
use serde_json::json;

use crate::studio::client::Studio;
use crate::studio::request::Asked;
use crate::studio::routes::api::answer;

/// The addresses asked, each as the browser would ask it by itself.
#[derive(Deserialize)]
pub struct Batch {
    pub calls: Vec<String>,
}
/// Many questions in one request. Each answer is sent as soon as it is there.
#[post("/studio/api/batch")]
pub async fn batch(app: Arc<App>, ctx: Admin, Json(sent): Json<Batch>) -> Result<Response> {
    if sent.calls.len() > 40 {
        return Err(Error::invalid("At most 40 questions at once."));
    }
    let studio = Studio { app, ctx: ctx.0 };
    let work: FuturesUnordered<_> = sent
        .calls
        .into_iter()
        .enumerate()
        .map(|(id, address)| {
            let studio = studio.clone();
            async move {
                let (status, body) = match split_address(&address) {
                    Some((path, query)) => {
                        match answer(&studio, "GET", &path, &query, json!({})).await {
                            Ok(a) => a.parts(),
                            Err(e) => (e.status, json!({"error": e.code, "message": e.message})),
                        }
                    }
                    None => {
                        (Status::BAD_REQUEST, json!({"message": "That is not an address."}))
                    }
                };
                Ok::<_, std::convert::Infallible>(format!(
                    "{}\n",
                    json!({"id": id, "status": status.as_u16(), "body": body})
                ))
            }
        })
        .collect();
    Ok((
        [(header::CONTENT_TYPE, "application/x-ndjson"), (header::CACHE_CONTROL, "no-store")],
        Body::stream(work.map(|line| line)),
    )
        .into_response())
}

/// An address as its path and its query. `None` when it is not one.
fn split_address(address: &str) -> Option<(String, Asked)> {
    let uri: http::Uri = address.parse().ok()?;
    let query = Query::<Asked>::try_from_uri(&uri).map(|query| query.0).unwrap_or_default();
    Some((uri.path().to_owned(), query))
}
