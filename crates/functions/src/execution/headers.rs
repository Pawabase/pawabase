//! The headers a function gets, and the response made of its answer.

use axum::body::Body;
use axum::http::{HeaderMap, HeaderName, HeaderValue, StatusCode};
use axum::response::Response;
use kernel::Ctx;

use crate::execution::Answer;
use crate::wire;

/// The caller's headers, as the code gets them. A key that opens the whole project is not among them: code that logs its headers must not have it.
pub fn headers_for(ctx: &Ctx, headers: &HeaderMap) -> Vec<(String, String)> {
    let hidden = |name: &str, value: &str| match name {
        "host" | "forwarded" | "x-real-ip" | "x-pawabase-queue" => true,
        "apikey" => ctx.credential.is_service(),
        "authorization" => ctx.credential.is_service() || value.contains("pb_sk_"),
        _ => wire::is_hop(name) || name.starts_with("x-forwarded-"),
    };
    let mut kept: Vec<_> = headers
        .iter()
        .filter_map(|(name, value)| {
            Some((name.as_str().to_owned(), value.to_str().ok()?.to_owned()))
        })
        .filter(|(name, value)| !hidden(name, value))
        .collect();
    kept.push(("x-forwarded-for".into(), ctx.ip.clone()));
    kept
}

/// Turns a function's answer into the response the caller gets.
pub fn respond(answer: Answer) -> Response {
    let mut response = Response::new(Body::from(answer.body));
    *response.status_mut() = StatusCode::from_u16(answer.status).unwrap_or(StatusCode::BAD_GATEWAY);
    let headers = response.headers_mut();
    for (name, value) in answer.headers {
        if let (Ok(name), Ok(value)) = (HeaderName::try_from(name), HeaderValue::from_bytes(&value))
        {
            headers.append(name, value);
        }
    }
    headers
        .entry("x-content-type-options")
        .or_insert(HeaderValue::from_static("nosniff"));
    // Studio and people's sessions live at the same address: a page made by a function runs apart from them, unless it says how itself
    let page = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|kind| kind.contains("html") || kind.contains("xml"));
    if page {
        headers
            .entry("content-security-policy")
            .or_insert(HeaderValue::from_static(
                "sandbox allow-scripts allow-forms allow-popups allow-modals \
             allow-downloads allow-top-navigation-by-user-activation",
            ));
    }
    response
}
