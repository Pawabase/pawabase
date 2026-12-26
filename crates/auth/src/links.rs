//! The pages our emails open. A mail scanner opens links too, so opening one changes nothing: the button does.

use std::sync::Arc;
use axum::{Form, Router, extract::{Path, Query}, http::StatusCode, response::{Html, IntoResponse, Redirect, Response}, routing::get};
use kernel::{App, Error, Open, Result};
use serde::Deserialize;
use serde_json::Value;
use crate::{email, service::Svc, templates::escape};

pub fn routes() -> Router<Arc<App>> { Router::new().route("/auth/v1/links/{kind}", get(open).post(press)) }

#[derive(Deserialize)] struct Link { #[serde(default)] token: String, redirect_to: Option<String> }
#[derive(Deserialize)] struct Pressed { #[serde(default)] token: String, redirect_to: Option<String>, password: Option<String> }

async fn open(svc: Svc, _: Open, Path(kind): Path<String>, Query(link): Query<Link>) -> Response {
    let project = match svc.settings().await { Ok(settings) => settings.project_name.clone(), Err(error) => return refused(&error) };
    let (title, words, button) = match kind.as_str() {
        "verify" => ("Confirm your email address", format!("This finishes your account at {project}."), "Confirm"),
        "magic" => ("Sign in", format!("Continue to {project}."), "Sign in"),
        "email_change" => ("Confirm your new email address", format!("You will use it for {project} from now on."), "Confirm"),
        "recovery" => {
            let works = match svc.app.db().await { Ok(client) => email::can_recover(&client, &link.token).await, Err(error) => return refused(&error) };
            if !works { return refused(&crate::codes::spent()); }
            ("Choose a new password", format!("For your account at {project}."), "Save")
        }
        "invite" => return page(StatusCode::OK, "You are invited", &format!("Sign in to {project} with the address this was sent to, and accept the invitation there."), ""),
        _ => return page(StatusCode::NOT_FOUND, "Nothing here", "This link leads nowhere.", ""),
    };
    let password = if kind == "recovery" { "<label for=p>New password</label><input id=p name=password type=password autocomplete=new-password required autofocus>" } else { "" };
    let redirect = link.redirect_to.map(|to| format!("<input type=hidden name=redirect_to value=\"{}\">", escape(&to))).unwrap_or_default();
    page(StatusCode::OK, title, &words, &format!("<form method=post action=\"/auth/v1/links/{kind}\"><input type=hidden name=token value=\"{}\">{redirect}{password}<button>{button}</button></form>", escape(&link.token)))
}
async fn press(svc: Svc, ctx: Open, Path(kind): Path<String>, Form(sent): Form<Pressed>) -> Response {
    match pressed(&svc, &ctx, &kind, sent).await { Ok(response) => response, Err(error) => refused(&error) }
}
async fn pressed(svc: &Svc, ctx: &Open, kind: &str, sent: Pressed) -> Result<Response> {
    svc.slow(ctx, "code", 30)?;
    let to = svc.settings().await?.redirect(sent.redirect_to.as_deref())?;
    let answer = match kind {
        "verify" => email::verified(svc, ctx, &sent.token).await?,
        "magic" => email::by_link(svc, ctx, &sent.token).await?,
        "recovery" => email::new_password(svc, ctx, &sent.token, sent.password.as_deref().unwrap_or_default()).await?,
        "email_change" => email::changed(svc, ctx, &sent.token).await?,
        _ => return Err(Error::not_found("This link leads nowhere.")),
    };
    Ok(match to { Some(to) => hand_over(&to, &answer), None => page(StatusCode::OK, "All done", "You can close this page and go back to the app.", "") })
}
/// Sends a browser back to the app with its session, after the `#` where no server sees it.
pub fn hand_over(to: &str, answer: &Value) -> Response {
    let mut fragment = url::form_urlencoded::Serializer::new(String::new());
    for name in ["access_token", "refresh_token", "expires_in", "token_type", "mfa_required", "mfa_token", "linked", "error"] {
        match answer.get(name) { Some(Value::String(text)) => { fragment.append_pair(name, text); } Some(Value::Null) | None => {} Some(other) => { fragment.append_pair(name, &other.to_string()); } }
    }
    let fragment = fragment.finish();
    private(Redirect::to(&if fragment.is_empty() { to.to_owned() } else { format!("{to}#{fragment}") }).into_response())
}
pub fn refused(error: &Error) -> Response { page(error.status, "That did not work", &error.message, "") }

fn private(mut response: Response) -> Response {
    for (name, value) in [("cache-control", "no-store"), ("referrer-policy", "no-referrer")] { response.headers_mut().insert(name, value.parse().expect("a header")); }
    response
}
/// `more` is HTML of ours; everything else is text.
pub fn page(status: StatusCode, title: &str, words: &str, more: &str) -> Response {
    let html = format!("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content=\"width=device-width,initial-scale=1\"><title>{0}</title><style>
:root{{color-scheme:light dark}}body{{margin:0;min-height:100vh;display:grid;place-items:center;font:15px/1.5 system-ui,sans-serif}}main{{width:320px;padding:32px 20px}}h1{{font-size:20px;margin:0 0 8px}}p{{margin:0 0 20px;opacity:.7}}
label{{display:block;font-size:13px;margin:0 0 6px}}input:not([type=hidden]){{width:100%;box-sizing:border-box;padding:10px 12px;margin:0 0 16px;border:1px solid #8886;border-radius:8px;font:inherit}}
button{{width:100%;padding:10px;border:0;border-radius:8px;background:CanvasText;color:Canvas;font:inherit;font-weight:600;cursor:pointer}}</style></head><body><main><h1>{0}</h1><p>{1}</p>{more}</main></body></html>", escape(title), escape(words));
    let mut response = private((status, Html(html)).into_response());
    for (name, value) in [("content-security-policy", "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"), ("x-frame-options", "DENY"), ("x-content-type-options", "nosniff")] { response.headers_mut().insert(name, value.parse().expect("a header")); }
    response
}
