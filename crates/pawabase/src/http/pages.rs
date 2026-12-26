//! Studio's pages: files made once, sent as they are, at every address the API does not answer.
//!
//! Studio is a single page that decides by the address what to show. So any address that is not
//! the API's and not a file gets the same page, `_shell.html`.

use std::{convert::Infallible, path::Path};

use axum::{
    Router,
    extract::Request,
    http::{HeaderName, HeaderValue, Method, StatusCode, header},
    middleware::{Next, from_fn},
    response::{IntoResponse, Response},
};
use tower_http::services::ServeDir;

/// What Studio's pages may load and run.
///
/// The page starts itself with a few lines of its own script, which is why inline scripts are
/// allowed. Nobody may put Studio in a frame, so its buttons cannot be clicked from another site.
const RULES: &str = concat!(
    "default-src 'self'; ",
    "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; ",
    "img-src 'self' data: blob: https: http:; ",
    "media-src 'self' blob: https:; ",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; ",
    "font-src 'self' data: https://fonts.gstatic.com; ",
    "connect-src 'self' ws: wss: https: http://localhost:* http://127.0.0.1:*; ",
    "worker-src 'self' blob:; ",
    "frame-src 'self' blob: https:; ",
    "frame-ancestors 'none'; ",
    "base-uri 'self'; ",
    "form-action 'self'; ",
    "object-src 'none'",
);
/// Where the API is. A wrong address there is a 404, not a page.
const API: [&str; 11] = [
    "rest",
    "auth",
    "mail",
    "functions",
    "webhooks",
    "realtime",
    "storage",
    "control",
    "logs",
    "healthz",
    "openapi.json",
];

/// Marks an answer as Studio's own, which is no traffic of the project's.
#[derive(Clone, Copy)]
pub struct Page;

/// Whether `path` is for a page. Studio has pages at `/auth`, `/functions` and so on; the API under
/// the same names always has a version (`/auth/v1`), which tells them apart.
fn is_page(path: &str) -> bool {
    let mut parts = path.trim_start_matches('/').split('/');
    let first = parts.next().unwrap_or_default();
    let second = parts.next().unwrap_or_default();
    let has_version = second == "v1" || second.starts_with("v1.");
    let has_no_version = matches!(first, "healthz" | "openapi.json");
    !(API.contains(&first) && (has_version || has_no_version))
}

/// Whether `path` is one of the addresses Studio itself asks, as opposed to the project's API.
pub fn own(path: &str) -> bool {
    path.starts_with("/studio/")
        || path.starts_with("/logs/v1/")
        || matches!(path, "/session" | "/config.json")
}

/// Adds Studio's pages to `api`, from the folder they were built into.
///
/// Without that folder the API works as before; a warning says where Studio was looked for.
pub fn around(api: Router, built: &Path) -> Router {
    let page = built.join("_shell.html");
    if !page.is_file() {
        tracing::warn!(looked_in = %built.display(), "there is no Studio here");
        return api.fallback(super::nothing);
    }
    // Read once and kept until the program ends, so it is never copied for a request.
    let html: &'static str = Box::leak(
        std::fs::read_to_string(&page)
            .unwrap_or_default()
            .into_boxed_str(),
    );
    let shell = tower::service_fn(move |request: Request| async move {
        let path = request.uri().path();
        // A file that is missing in `assets` is an old one. Sending the page in its place would
        // make the browser run HTML as a script.
        let wants_page = matches!(*request.method(), Method::GET | Method::HEAD)
            && is_page(path)
            && !path.starts_with("/assets/");
        Ok::<Response, Infallible>(if wants_page {
            ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], html).into_response()
        } else {
            super::nothing().await.into_response()
        })
    });
    let files = Router::new()
        .fallback_service(
            ServeDir::new(built)
                .append_index_html_on_directories(false)
                .precompressed_gzip()
                .fallback(shell),
        )
        .layer(from_fn(dress));
    api.fallback_service(files)
}

/// Gives Studio's files their headers, and marks them as Studio's.
async fn dress(request: Request, next: Next) -> Response {
    // Names in `assets` change with what is in them, so a browser may keep those for good. The page
    // itself is always asked for again, or an update would not be seen.
    let kept = request.uri().path().starts_with("/assets/");
    let mut response = next.run(request).await;
    if !response.status().is_success() && response.status() != StatusCode::NOT_MODIFIED {
        return response;
    }
    let cache = if kept {
        "public, max-age=31536000, immutable"
    } else {
        "no-cache"
    };
    let headers: [(HeaderName, &'static str); 4] = [
        (header::CACHE_CONTROL, cache),
        (header::CONTENT_SECURITY_POLICY, RULES),
        (header::REFERRER_POLICY, "same-origin"),
        (header::X_FRAME_OPTIONS, "DENY"),
    ];
    for (name, value) in headers {
        response
            .headers_mut()
            .insert(name, HeaderValue::from_static(value));
    }
    response.extensions_mut().insert(Page);
    response
}
