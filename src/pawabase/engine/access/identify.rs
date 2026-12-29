//! The first thing that happens to every request: finding out who it is from.

use ax1s_http::{
    HeaderMap, IntoResponse, Next, Request, RequestExt, Response, header::AUTHORIZATION,
};
use std::{sync::Arc, time::Duration};

use serde::Deserialize;

use super::{Ctx, address};
use crate::engine::{
    App, Credential, Error, Result,
    allowance::Meter,
    keys::{Keys, STUDIO},
};

/// The project's API. Closing the project for maintenance closes these.
const API: [&str; 7] = [
    "/rest/v1",
    "/auth/v1",
    "/functions/v1",
    "/webhooks/v1",
    "/realtime/v1",
    "/storage/v1",
    "/mail/v1",
];
const SOCKET: &str = "/realtime/v1/socket";
const LONGEST_AGENT: usize = 300;

/// Why a WebSocket's key or token was refused.
///
/// A browser never sees the status of a refused handshake, only a close code. So such a request
/// goes on with this in its extensions, and realtime opens the socket and closes it with the
/// reason.
#[derive(Clone, Debug)]
pub struct Refused {
    pub code: &'static str,
    pub message: String,
}

/// What a token for Studio says.
#[derive(Deserialize)]
struct StudioToken {
    sub: String,
    email: String,
}

/// The middleware around every part: works out the [`Ctx`] and leaves it on the request, and on
/// the answer for the request log.
///
/// A wrong key or token is refused here. A missing one is not: whether one is needed depends on
/// the address, which the handler says by what it asks for.
pub async fn identify(mut request: Request, next: Next) -> Response {
    let Some(app) = request.shared::<Arc<App>>().cloned() else {
        return Error::internal("the app is not shared").into_response();
    };
    // One from inside has a context already: whoever called was worked out before.
    if request.extensions().get::<Ctx>().is_none() {
        let read = match read(&app, &request) {
            Ok((mut ctx, Some(key))) => super::caller_of(&app, &key, &ctx.ip).await.map(|caller| {
                ctx.caller = Some(caller);
                ctx
            }),
            Ok((ctx, None)) => Ok(ctx),
            Err(error) => Err(error),
        };
        match read {
            Ok(ctx) => {
                request.extensions_mut().insert(ctx);
            }
            Err(error) if request.uri().path() == SOCKET => {
                request
                    .extensions_mut()
                    .insert(Refused { code: error.code, message: error.message });
            }
            Err(error) => return error.into_response(),
        }
    }
    let ctx = request.extensions().get::<Ctx>().cloned();
    let mut response = next.run(request).await;
    if let Some(ctx) = ctx {
        response.extensions_mut().insert(ctx);
    }
    response
}

fn header<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name)?.to_str().ok().map(str::trim).filter(|value| !value.is_empty())
}

/// A key or token from the address, where headers cannot carry it.
///
/// A browser cannot set headers on a WebSocket, an event stream or a picture. Only realtime and
/// Studio need that; elsewhere an address must not hold a secret, since addresses are written to
/// logs and shared.
fn from_query(request: &Request, name: &str) -> Option<String> {
    let path = request.uri().path();
    if !path.starts_with("/realtime/") && !path.starts_with("/studio/") {
        return None;
    }
    reqwest::Url::parse(&format!("http://x/?{}", request.uri().query()?))
        .ok()?
        .query_pairs()
        .find(|(key, value)| key == name && !value.is_empty())
        .map(|(_, value)| value.into_owned())
}

/// `Authorization: Bearer …`
fn bearer(headers: &HeaderMap) -> Option<String> {
    let (kind, token) = headers.get(AUTHORIZATION)?.to_str().ok()?.split_once(' ')?;
    kind.eq_ignore_ascii_case("bearer").then(|| token.trim().to_owned())
}

/// Someone in Studio, when `token` is one of its tokens.
fn studio(keys: &Keys, token: &str) -> Option<Credential> {
    let token = keys.check::<StudioToken>(token, STUDIO).ok()?;
    Some(Credential::Studio { id: token.sub, email: token.email })
}

/// Refuses what the project's plan has no room for. Studio always works.
fn within_plan(app: &App, ctx: &Ctx) -> Result<()> {
    let allowance = &app.allowance;
    allowance.room(Meter::Requests, 1)?;
    allowance.room(Meter::Traffic, 1)?;
    if ctx.path.starts_with("/rest/v1") && !matches!(&*ctx.method, "GET" | "HEAD" | "DELETE") {
        allowance.room(Meter::Database, 1)?;
    }
    if let Some(most) = allowance.most("rate_limit") {
        let window = allowance.most("rate_window").unwrap_or(60) as u64;
        app.limits.hit("plan:requests", most as u32, Duration::from_secs(window))?;
    }
    Ok(())
}

/// The device a request says it comes from. Short or strange words are taken for none: whoever
/// knows the word may be spared the second step.
fn device(headers: &HeaderMap) -> Option<String> {
    let cookies = header(headers, "cookie").unwrap_or_default();
    let cookie = cookies.split(';').find_map(|one| one.trim().strip_prefix("pb_device="));
    header(headers, "x-device-id")
        .or(cookie)
        .filter(|word| {
            (16..=64).contains(&word.len())
                && word.bytes().all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        })
        .map(str::to_owned)
}

/// The context, and a person's or a machine's own key that still has to be looked up.
fn read(app: &App, request: &Request) -> Result<(Ctx, Option<String>)> {
    let headers = request.headers();
    let ip = address(headers, request.ip(), app.settings.trusted_proxies);
    if app.settings.rate_per_minute > 0 {
        app.limits.hit(
            &format!("ip:{ip}"),
            app.settings.rate_per_minute,
            Duration::from_secs(60),
        )?;
    }

    let keys = app.keys();
    let key = header(headers, "apikey")
        .map(str::to_owned)
        .or_else(|| from_query(request, "apikey"))
        .or_else(|| from_query(request, "ticket"));
    let token = bearer(headers)
        .or_else(|| from_query(request, "access_token"))
        .or_else(|| from_query(request, "token"));
    let mut ctx = Ctx {
        ip,
        agent: header(headers, "user-agent")
            .map(|agent| agent.chars().take(LONGEST_AGENT).collect()),
        device: device(headers),
        method: request.method().to_string(),
        path: request.uri().path().to_owned(),
        values: keys.values.clone(),
        ..Default::default()
    };

    let mut own_key = None;
    if let Some(key) = &key {
        ctx.credential = match studio(&keys, key).filter(|_| !key.starts_with("pb_")) {
            Some(found) => found,
            None => keys.credential(key, &ctx.ip, &ctx.method, &ctx.path)?,
        };
    }
    // Many clients send the key a second time as the token. That is nobody signed in.
    if let Some(token) = token.filter(|token| Some(token) != key.as_ref()) {
        if token.starts_with("pb_") {
            let found = keys.credential(&token, &ctx.ip, &ctx.method, &ctx.path)?;
            if ctx.credential == Credential::None {
                ctx.credential = found;
            }
        } else if super::is_caller_key(&token) {
            own_key = Some(token);
        } else if let Some(found) = studio(&keys, &token) {
            ctx.credential = found;
        } else {
            ctx.caller = Some(keys.caller(&token)?);
        }
    }

    // Studio itself, and signing in to it, always work: or nobody could open the project again.
    let is_api = API.iter().any(|prefix| ctx.path.starts_with(prefix))
        && !ctx.path.starts_with("/auth/v1/studio/");
    if is_api && let Some(error) = keys.closed(&ctx.credential) {
        return Err(error);
    }
    if is_api && !matches!(ctx.credential, Credential::Studio { .. }) {
        within_plan(app, &ctx)?;
    }
    Ok((ctx, own_key))
}
