//! Studio's pages: files made once, sent as they are, at every address the API does not answer.

use std::path::Path;
use axum::{Router, extract::Request, http::{HeaderValue, Method, StatusCode, header}, middleware::{Next, from_fn}, response::{IntoResponse, Response}};
use tower_http::services::ServeDir;

/// The page starts itself with a few lines of its own script.
const RULES: &str = "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; img-src 'self' data: blob: https: http:; media-src 'self' blob: https:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; connect-src 'self' ws: wss: https: http://localhost:* http://127.0.0.1:*; worker-src 'self' blob:; frame-src 'self' blob: https:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'";
/// Where the API is: a wrong address there is a 404, not a page.
const API: [&str; 11] = ["rest", "auth", "mail", "functions", "webhooks", "realtime", "storage", "control", "logs", "healthz", "openapi.json"];
pub fn ours(path: &str) -> bool {
    let mut parts = path.trim_start_matches('/').split('/');
    let (first, second) = (parts.next().unwrap_or_default(), parts.next().unwrap_or_default());
    // Studio has pages at /auth, /functions and so on; the API under them always has a version
    !(API.contains(&first) && (second == "v1" || second.starts_with("v1.") || matches!(first, "healthz" | "openapi.json")))
}

/// What Studio asks for itself.
pub fn own(path: &str) -> bool { path.starts_with("/studio/") || path.starts_with("/logs/v1/") || matches!(path, "/session" | "/config.json") }

pub fn around(api: Router, built: &Path) -> Router {
    let page = built.join("_shell.html");
    if !page.is_file() { tracing::warn!(looked_in = %built.display(), "there is no Studio here"); return api.fallback(crate::edge::nothing); }
    let html: &'static str = Box::leak(std::fs::read_to_string(&page).unwrap_or_default().into_boxed_str());
    let shell = tower::service_fn(move |request: Request| async move {
        let asks = matches!(*request.method(), Method::GET | Method::HEAD) && ours(request.uri().path()) && !request.uri().path().starts_with("/assets/");
        Ok::<Response, std::convert::Infallible>(if asks { ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], html).into_response() } else { crate::edge::nothing().await.into_response() })
    });
    let files = Router::new().fallback_service(ServeDir::new(built).append_index_html_on_directories(false).precompressed_gzip().fallback(shell)).layer(from_fn(dress));
    api.fallback_service(files)
}
async fn dress(request: Request, next: Next) -> Response {
    // names in assets change with what is in them; the page itself is always asked for again
    let kept = request.uri().path().starts_with("/assets/");
    let mut response = next.run(request).await;
    if !response.status().is_success() && response.status() != StatusCode::NOT_MODIFIED { return response; }
    for (name, value) in [(header::CACHE_CONTROL, if kept { "public, max-age=31536000, immutable" } else { "no-cache" }), (header::CONTENT_SECURITY_POLICY, RULES), (header::REFERRER_POLICY, "same-origin"), (header::X_FRAME_OPTIONS, "DENY")] { response.headers_mut().insert(name, HeaderValue::from_static(value)); }
    response.extensions_mut().insert(Page);
    response
}
/// Marks an answer as Studio's own, which is no traffic of the project's.
#[derive(Clone, Copy)] pub struct Page;
