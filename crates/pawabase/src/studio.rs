//! Studio: files made once, sent as they are.

use std::path::Path;
use axum::{Router, http::{HeaderValue, header}, response::Redirect, routing::get};
use tower_http::{services::{ServeDir, ServeFile}, set_header::SetResponseHeaderLayer};

const RULES: &str = "default-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; connect-src 'self' ws: wss:; worker-src 'self' blob:; frame-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'";

pub fn routes(built: &Path) -> Router {
    if !built.join("index.html").is_file() { tracing::warn!(looked_in = %built.display(), "there is no Studio here"); return Router::new(); }
    let set = |name, value: &'static str| SetResponseHeaderLayer::overriding(name, HeaderValue::from_static(value));
    // names in assets change with what is in them; the page itself is always asked for again
    let assets = Router::new().fallback_service(ServeDir::new(built.join("assets"))).layer(set(header::CACHE_CONTROL, "public, max-age=31536000, immutable"));
    let index = ServeFile::new(built.join("index.html"));
    // what is nested at /studio does not answer /studio/ itself
    let pages = Router::new().route_service("/studio/", index.clone()).nest("/studio", Router::new().fallback_service(ServeDir::new(built).fallback(index))).layer(set(header::CACHE_CONTROL, "no-cache"));
    Router::new().nest("/studio/assets", assets).merge(pages).route("/", get(|| async { Redirect::temporary("/studio/") }))
        .layer(set(header::CONTENT_SECURITY_POLICY, RULES)).layer(set(header::REFERRER_POLICY, "same-origin")).layer(set(header::X_FRAME_OPTIONS, "DENY"))
}
