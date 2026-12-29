//! Bot protection for the app's own forms: the script for a page, what it asks, and what the form's
//! server asks.

use std::collections::HashMap;

use ax1s_http::{HeaderMap, IntoResponse, Response, get, post};
use bytes::Bytes;
use serde::Deserialize;
use serde_json::Value;

use crate::auth::{
    captcha::{self, is_action},
    service::{Body, Svc, unprocessable},
};
use crate::engine::{Ctx, Error, Json, Open, Result};

const WIDGET: &str = include_str!("../captcha/widget.js");

/// So many a minute from one address: an office has many people behind one.
const A_MINUTE: u32 = 90;

/// `GET /auth/v1/captcha/widget.js`: puts the check on any form, without other code.
#[get("/auth/v1/captcha/widget.js")]
pub async fn widget(_: Open) -> Response {
    let headers = [
        ("content-type", "text/javascript; charset=utf-8"),
        ("cache-control", "public, max-age=3600"),
        // for pages on other sites
        ("cross-origin-resource-policy", "cross-origin"),
    ];
    (headers, WIDGET).into_response()
}

/// What is going to be done, and with what was solved.
#[derive(Deserialize)]
pub struct Check {
    #[serde(default)]
    action: Option<String>,
    #[serde(default)]
    email: Option<String>,
    #[serde(default)]
    token: Option<String>,
}

impl Check {
    fn action(&self) -> Result<&str> {
        let action = self.action.as_deref().unwrap_or("signin");
        if !is_action(action) {
            return Err(unprocessable(
                "action is a way to sign in, or your form's name: up to 32 small letters, digits, \
                    _ and -.",
            ));
        }
        Ok(action)
    }
}

/// `POST /auth/v1/captcha/challenge`: what to solve before an action, and whether it is needed now.
#[post("/auth/v1/captcha/challenge")]
pub async fn challenge(svc: Svc, ctx: Ctx, Body(sent): Body<Check>) -> Result<Json<Value>> {
    svc.slow(&ctx, "captcha", A_MINUTE)?;
    let settings = svc.settings().await?;
    let account = sent.email.as_deref();
    Ok(Json(captcha::prepare(&svc, &settings.captcha, &ctx, sent.action()?, account)))
}

/// `POST /auth/v1/captcha/redeem`: swaps what was solved for a pass, good once and for five
/// minutes.
#[post("/auth/v1/captcha/redeem")]
pub async fn redeem(
    svc: Svc,
    ctx: Ctx,
    headers: HeaderMap,
    Body(sent): Body<Check>,
) -> Result<Json<Value>> {
    svc.slow(&ctx, "captcha", A_MINUTE)?;
    let settings = svc.settings().await?;
    let site = ["origin", "referer"].iter().find_map(|name| {
        let url = reqwest::Url::parse(headers.get(*name)?.to_str().ok()?).ok()?;
        url.host_str().map(str::to_ascii_lowercase)
    });
    let asked = captcha::Asked {
        ctx: &ctx,
        action: sent.action()?,
        account: None,
        token: sent.token.as_deref().map(str::trim).filter(|token| !token.is_empty()),
    };
    captcha::redeem(&svc, &settings.captcha, &asked, site.as_deref()).await.map(Json)
}

/// `POST /auth/v1/captcha/siteverify`: whether a pass is good, for the form's server. JSON or a
/// form with `response`, and `remoteip` and `action` if you like. Always a 200.
#[post("/auth/v1/captcha/siteverify")]
pub async fn site_verify(svc: Svc, ctx: Ctx, body: Bytes) -> Result<Json<Value>> {
    if !ctx.credential.is_service() {
        return Err(Error::forbidden("Ask this from your server, with a secret key.")
            .code("secret_key_needed"));
    }
    let body = std::str::from_utf8(&body).map_err(|_| unprocessable("Send JSON or a form."))?;
    let sent: HashMap<String, Value> = if body.trim_start().starts_with('{') {
        serde_json::from_str(body).map_err(|_| unprocessable("Send JSON or a form."))?
    } else {
        // a form is written like what stands after the ? of an address
        let mut url = reqwest::Url::parse("http://x/").map_err(Error::internal)?;
        url.set_query(Some(body));
        url.query_pairs().map(|(name, value)| (name.into_owned(), value.into())).collect()
    };
    let text = |name: &str| {
        sent.get(name).and_then(Value::as_str).map(str::trim).filter(|text| !text.is_empty())
    };
    let pass = text("response").or(text("token")).unwrap_or_default();
    Ok(Json(captcha::site_verify(&svc, pass, text("remoteip"), text("action"))))
}
