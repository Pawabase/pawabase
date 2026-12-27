//! Studio's pages: files made once, sent as they are, at every address the API does not answer.
//!
//! Studio is a single page that decides by the address what to show. So any address that is not
//! the API's and not a file gets the same page, `_shell.html`.

use std::path::Path;

use ax1s_http::{
    Folder, HeaderName, HeaderValue, Html, IntoResponse, Method, Redirect, Request, Response,
    header,
};
use bytes::Bytes;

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
const API: [&str; 14] = [
    "rest",
    "auth",
    "mail",
    "functions",
    "webhooks",
    "realtime",
    "storage",
    "control",
    "logs",
    "platform",
    "ops",
    "health",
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
    let has_no_version = matches!(first, "health" | "healthz" | "openapi.json");
    !(API.contains(&first) && (has_version || has_no_version))
}

/// Whether `path` is one of the addresses Studio itself asks, as opposed to the project's API.
pub fn own(path: &str) -> bool {
    path.starts_with("/studio/")
        || path.starts_with("/logs/v1/")
        || matches!(path, "/session" | "/config.json")
}

/// Studio's pages, from the folder they were built into.
pub struct Pages(Option<Built>);

struct Built {
    files: Folder,
    /// Read once and kept, so it is never copied for a request.
    shell: Bytes,
}

impl Pages {
    /// Without that folder the API works as before; a warning says where Studio was looked for.
    pub fn open(built: &Path) -> Self {
        let Ok(shell) = std::fs::read(built.join("_shell.html")) else {
            tracing::warn!(looked_in = %built.display(), "there is no Studio here");
            return Self(None);
        };
        Self(Some(Built { files: Folder::new(built), shell: shell.into() }))
    }

    /// Answers a request that no part answers.
    pub async fn answer(&self, request: Request) -> Response {
        let (method, path) = (request.method(), request.uri().path());
        let Some(built) = &self.0 else { return super::nothing().await.into_response() };
        // Studio is at `/`. Whoever guesses finds it.
        if matches!(path, "/studio" | "/studio/") {
            return dress(Redirect::to("/").into_response(), path);
        }
        if let Some(file) = built.files.find(method, path, request.headers()).await {
            return dress(file, path);
        }
        // A file that is missing in `assets` is an old one. Sending the page in its place would
        // make the browser run HTML as a script.
        let wants_page = matches!(*method, Method::GET | Method::HEAD)
            && is_page(path)
            && !path.starts_with("/assets/");
        match wants_page {
            true => dress(Html(built.shell.clone()).into_response(), path),
            false => super::nothing().await.into_response(),
        }
    }
}

/// Gives Studio's files their headers, and marks them as Studio's.
fn dress(mut response: Response, path: &str) -> Response {
    // Names in `assets` change with what is in them, so a browser may keep those for good. The page
    // itself is always asked for again, or an update would not be seen.
    let cache = match path.starts_with("/assets/") {
        true => "public, max-age=31536000, immutable",
        false => "no-cache",
    };
    let headers: [(HeaderName, &'static str); 4] = [
        (header::CACHE_CONTROL, cache),
        (header::CONTENT_SECURITY_POLICY, RULES),
        (header::REFERRER_POLICY, "same-origin"),
        (header::X_FRAME_OPTIONS, "DENY"),
    ];
    for (name, value) in headers {
        response.headers_mut().insert(name, HeaderValue::from_static(value));
    }
    response.extensions_mut().insert(Page);
    response
}
