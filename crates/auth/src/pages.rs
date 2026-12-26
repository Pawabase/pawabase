//! The few pages a browser sees: after a link in a mail, and around a trip to a provider.
//!
//! They hold tokens or are reached with one, so they are never cached, tell nobody where the
//! browser came from, load nothing and cannot be framed.

use axum::{
    http::StatusCode,
    response::{Html, IntoResponse, Redirect, Response},
};
use kernel::Error;
use serde_json::Value;

use crate::templates::escape;

/// How the pages look. It follows the browser's light or dark mode.
const STYLE: &str = concat!(
    "\n:root{color-scheme:light dark}",
    "body{margin:0;min-height:100vh;display:grid;place-items:center;font:15px/1.5 \
        system-ui,sans-serif}",
    "main{width:320px;padding:32px 20px}h1{font-size:20px;margin:0 0 8px}",
    "p{margin:0 0 20px;opacity:.7}",
    "\nlabel{display:block;font-size:13px;margin:0 0 6px}",
    "input:not([type=hidden]){width:100%;box-sizing:border-box;padding:10px 12px;\
        margin:0 0 16px;border:1px solid #8886;border-radius:8px;font:inherit}",
    "\nbutton{width:100%;padding:10px;border:0;border-radius:8px;\
        background:CanvasText;color:Canvas;font:inherit;font-weight:600;\
        cursor:pointer}",
);

/// What an app is told, of all that is in an answer.
const HANDED_OVER: [&str; 8] = [
    "access_token",
    "refresh_token",
    "expires_in",
    "token_type",
    "mfa_required",
    "mfa_token",
    "linked",
    "error",
];

/// Sends a browser back to the app with its session, after the `#` where no server sees it.
pub fn hand_over(to: &str, answer: &Value) -> Response {
    let mut fragment = url::form_urlencoded::Serializer::new(String::new());
    for name in HANDED_OVER {
        match answer.get(name) {
            Some(Value::String(text)) => {
                fragment.append_pair(name, text);
            }
            Some(Value::Null) | None => {}
            Some(other) => {
                fragment.append_pair(name, &other.to_string());
            }
        }
    }
    let fragment = fragment.finish();
    private(
        Redirect::to(&if fragment.is_empty() {
            to.to_owned()
        } else {
            format!("{to}#{fragment}")
        })
        .into_response(),
    )
}

/// An error, for someone who is looking at a browser.
pub fn refused(error: &Error) -> Response {
    page(error.status, "That did not work", &error.message, "")
}

/// Keeps an answer out of caches, and its address out of the next request.
fn private(mut response: Response) -> Response {
    for (name, value) in [
        ("cache-control", "no-store"),
        ("referrer-policy", "no-referrer"),
    ] {
        response
            .headers_mut()
            .insert(name, value.parse().expect("a header"));
    }
    response
}

/// One page. `more` is HTML of ours; everything else is text.
pub fn page(status: StatusCode, title: &str, words: &str, more: &str) -> Response {
    let (title, words) = (escape(title), escape(words));
    let html = format!(
        "<!doctype html><html lang=en><head><meta charset=utf-8>\
            <meta name=viewport content=\"width=device-width,initial-scale=1\">\
            <title>{title}</title><style>{STYLE}</style></head>\
            <body><main><h1>{title}</h1><p>{words}</p>{more}</main></body></html>"
    );
    let mut response = private((status, Html(html)).into_response());
    for (name, value) in [
        (
            "content-security-policy",
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; \
                frame-ancestors 'none'",
        ),
        ("x-frame-options", "DENY"),
        ("x-content-type-options", "nosniff"),
    ] {
        response
            .headers_mut()
            .insert(name, value.parse().expect("a header"));
    }
    response
}
