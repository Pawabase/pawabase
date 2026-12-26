//! Who a request comes from: worked out once, before any handler, and taken by handlers as [`Ctx`], [`Open`] or [`Admin`].

use std::{convert::Infallible, net::{IpAddr, SocketAddr}, ops::Deref, sync::Arc, time::Duration};
use axum::{extract::{ConnectInfo, FromRequestParts, Request, State}, http::{HeaderMap, header::AUTHORIZATION, request::Parts}, middleware::Next, response::{IntoResponse, Response}};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{App, Caller, Credential, Error, Result, caller::policy_context, keys::STUDIO};

/// A request with one of the project's keys (or from inside). The usual one.
#[derive(Clone, Debug, Default)]
pub struct Ctx {
    pub credential: Credential,
    /// Who is signed in, if anyone.
    pub caller: Option<Caller>,
    pub ip: String,
    pub agent: Option<String>,
    pub method: String,
    pub path: String,
    /// How many functions and events led here.
    pub depth: i32,
    /// The project's plain values, `$settings` in policies.
    pub values: Arc<Value>,
}
impl Ctx {
    /// A secret key by itself: past every policy. With someone's token beside it, the request is that person's.
    pub fn is_service(&self) -> bool { self.credential.is_service() && self.caller.is_none() }
    /// Who is signed in, or a 401.
    pub fn user(&self) -> Result<&Caller> { self.caller.as_ref().ok_or_else(|| Error::unauthorized("Sign in first.").code("not_signed_in")) }
    pub fn actor(&self) -> Option<&str> { self.caller.as_ref().map(|c| c.email.as_deref().unwrap_or(&c.id)).or_else(|| self.credential.actor()) }
    /// `$auth`, `$credential` and `$request` for policies.
    pub fn policy_context(&self) -> Value { policy_context(self.caller.as_ref(), &self.credential, json!({"method": self.method, "path": self.path, "ip": self.ip}), &self.values) }
    /// What a change is written down with (`pb.capture`).
    pub fn cause(&self) -> String { json!({"actor": self.actor(), "depth": self.depth}).to_string() }
}
/// A request that needs no key: webhooks from other services, links to files, sign-in with a provider.
#[derive(Clone, Debug)] pub struct Open(pub Ctx);
/// A secret key, or someone in Studio.
#[derive(Clone, Debug)] pub struct Admin(pub Ctx);
impl Deref for Open { type Target = Ctx; fn deref(&self) -> &Ctx { &self.0 } }
impl Deref for Admin { type Target = Ctx; fn deref(&self) -> &Ctx { &self.0 } }

impl<S: Send + Sync> FromRequestParts<S> for Open {
    type Rejection = Infallible;
    async fn from_request_parts(parts: &mut Parts, _: &S) -> std::result::Result<Self, Infallible> { Ok(Self(parts.extensions.get::<Ctx>().cloned().unwrap_or_default())) }
}
impl<S: Send + Sync> FromRequestParts<S> for Ctx {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self> {
        let ctx = parts.extensions.get::<Ctx>().cloned().unwrap_or_default();
        if ctx.credential == Credential::None { return Err(Error::unauthorized("Send one of this project's API keys in the apikey header.").code("missing_api_key")); }
        Ok(ctx)
    }
}
impl<S: Send + Sync> FromRequestParts<S> for Admin {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self> {
        let ctx = Ctx::from_request_parts(parts, state).await?;
        if !ctx.is_service() { return Err(Error::forbidden("This needs a secret key.").code("secret_key_needed")); }
        Ok(Self(ctx))
    }
}

fn header<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> { headers.get(name)?.to_str().ok().map(str::trim).filter(|v| !v.is_empty()) }
/// The address a request came from. Only as many `X-Forwarded-For` entries are believed as there are proxies of ours.
pub fn address(headers: &HeaderMap, peer: Option<IpAddr>, proxies: usize) -> String {
    let given: Vec<&str> = headers.get_all("x-forwarded-for").iter().filter_map(|v| v.to_str().ok()).flat_map(|v| v.split(',')).map(str::trim).collect();
    if proxies > 0 && let Some(ip) = given.len().checked_sub(proxies).and_then(|i| given.get(i)).or(given.first()).and_then(|v| v.parse::<IpAddr>().ok()) { return ip.to_string(); }
    peer.map(|ip| ip.to_canonical().to_string()).unwrap_or_default()
}
const API: [&str; 7] = ["/rest/v1", "/auth/v1", "/functions/v1", "/webhooks/v1", "/realtime/v1", "/storage/v1", "/mail/v1"];
const SOCKET: &str = "/realtime/v1/socket";
/// Why a WebSocket's key or token was refused. A browser never sees the status of a refused handshake, only a close code, so realtime opens the socket and closes it with one.
#[derive(Clone, Debug)] pub struct Refused { pub code: &'static str, pub message: String }
#[derive(Deserialize)] struct StudioToken { sub: String, email: String }

/// The first thing that happens to every request.
pub async fn identify(State(app): State<Arc<App>>, mut request: Request, next: Next) -> Response {
    // from inside: whoever called was worked out already
    if request.extensions().get::<Ctx>().is_none() {
        match read(&app, &request) {
            Ok(ctx) => { request.extensions_mut().insert(ctx); }
            Err(error) if request.uri().path() == SOCKET => { request.extensions_mut().insert(Refused { code: error.code, message: error.message }); }
            Err(error) => return error.into_response(),
        }
    }
    let ctx = request.extensions().get::<Ctx>().cloned();
    let mut response = next.run(request).await;
    // for the request log
    if let Some(ctx) = ctx { response.extensions_mut().insert(ctx); }
    response
}
fn read(app: &App, request: &Request) -> Result<Ctx> {
    let headers = request.headers();
    let peer = request.extensions().get::<ConnectInfo<SocketAddr>>().map(|c| c.0.ip());
    let ip = address(headers, peer, app.settings.trusted_proxies);
    if app.settings.rate_per_minute > 0 { app.limits.hit(format!("ip:{ip}"), app.settings.rate_per_minute, Duration::from_secs(60))?; }
    // a browser cannot set headers on a WebSocket, an event stream or a picture
    let query = |name: &str| -> Option<String> {
        if !["/realtime/", "/studio/"].iter().any(|p| request.uri().path().starts_with(p)) { return None; }
        reqwest::Url::parse(&format!("http://x/?{}", request.uri().query()?)).ok()?.query_pairs().find(|(k, v)| k == name && !v.is_empty()).map(|(_, v)| v.into_owned())
    };
    let keys = app.keys();
    let key = header(headers, "apikey").map(str::to_owned).or_else(|| query("apikey")).or_else(|| query("ticket"));
    let token = headers.get(AUTHORIZATION).and_then(|v| v.to_str().ok()).and_then(|v| v.split_once(' ')).filter(|(kind, _)| kind.eq_ignore_ascii_case("bearer")).map(|(_, t)| t.trim().to_owned()).or_else(|| query("access_token")).or_else(|| query("token"));
    let mut ctx = Ctx { ip, agent: header(headers, "user-agent").map(|a| a.chars().take(300).collect()), method: request.method().to_string(), path: request.uri().path().to_owned(), values: keys.values.clone(), ..Default::default() };
    let studio = |token: &str| keys.check::<StudioToken>(token, STUDIO).ok().map(|t| Credential::Studio { id: t.sub, email: t.email });
    if let Some(key) = &key { ctx.credential = match studio(key).filter(|_| !key.starts_with("pb_")) { Some(found) => found, None => keys.credential(key, &ctx.ip, &ctx.method, &ctx.path)? }; }
    if let Some(token) = token.filter(|t| Some(t) != key.as_ref()) {
        if token.starts_with("pb_") { let found = keys.credential(&token, &ctx.ip, &ctx.method, &ctx.path)?; if ctx.credential == Credential::None { ctx.credential = found; } }
        else if let Some(found) = studio(&token) { ctx.credential = found; }
        else { ctx.caller = Some(keys.caller(&token)?); }
    }
    // Studio itself, and signing in to it, always work
    if API.iter().any(|p| ctx.path.starts_with(p)) && !ctx.path.starts_with("/auth/v1/studio/") && let Some(error) = keys.closed(&ctx.credential) { return Err(error); }
    Ok(ctx)
}
