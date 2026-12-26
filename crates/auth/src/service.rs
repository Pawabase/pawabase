//! What the handlers share, and how a request's body is read.

use std::{net::IpAddr, ops::Deref, sync::Arc, time::Duration};
use axum::{body::Bytes, extract::{FromRequest, FromRequestParts, Request}, http::{StatusCode, request::Parts}};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use hmac::{Hmac, Mac};
use kernel::{App, Ctx, Error, Result, settings::Settings};
use serde::de::DeserializeOwned;
use sha2::Sha256;
use crate::{config::Config, mail::Mail, oidc::Discovery, passwords::Passwords};

pub struct Auth { pub passwords: Passwords, pub mail: Mail, pub discovery: Discovery, pub config: Config }
impl Auth {
    pub fn new(settings: &Settings) -> anyhow::Result<Self> {
        Ok(Self { passwords: Passwords::new()?, mail: Mail::new(settings)?, discovery: Discovery::new(settings), config: Config::default() })
    }
}
/// The project and this part of it.
#[derive(Clone)]
pub struct Svc { pub app: Arc<App>, pub auth: Arc<Auth> }
impl Deref for Svc { type Target = Auth; fn deref(&self) -> &Auth { &self.auth } }
impl FromRequestParts<Arc<App>> for Svc {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Arc<App>) -> Result<Self> {
        Ok(Self { app: app.clone(), auth: parts.extensions.get::<Arc<Auth>>().cloned().ok_or_else(|| Error::internal("auth is not installed"))? })
    }
}
impl Svc {
    /// A word only this server can work out from another one. `purpose` keeps its uses apart.
    pub fn derive(&self, purpose: &str, from: &str) -> String {
        let mut mac = Hmac::<Sha256>::new_from_slice(self.app.settings.secret.as_bytes()).expect("any length");
        mac.update(format!("auth {purpose}\0{from}").as_bytes());
        URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    }
    /// So many of `what` a minute from one address. A server with a secret key speaks for many people, so it is not counted.
    pub fn slow(&self, ctx: &Ctx, what: &str, a_minute: u32) -> Result<()> {
        if ctx.credential.is_service() { return Ok(()); }
        self.app.limits.hit(format!("auth:{what}:{}", network(&ctx.ip)), a_minute, Duration::from_secs(60))
    }
    /// So many of `what` about one thing: an address mail goes to, an account.
    pub fn most(&self, what: &str, about: &str, most: u32, window: Duration) -> Result<()> { self.app.limits.hit(Self::counted(what, about), most, window) }
    pub fn forgive(&self, what: &str, about: &str) { self.app.limits.forget(&Self::counted(what, about)); }
    fn counted(what: &str, about: &str) -> String { format!("auth:{what}:{}", kernel::crypto::sha256(about)) }
}
/// One home has a whole /64 of IPv6 addresses.
fn network(ip: &str) -> String {
    match ip.parse::<IpAddr>() { Ok(IpAddr::V6(v6)) => { let s = v6.segments(); format!("{:x}:{:x}:{:x}:{:x}", s[0], s[1], s[2], s[3]) } _ => ip.to_owned() }
}

pub fn unprocessable(message: impl Into<String>) -> Error { Error::new(StatusCode::UNPROCESSABLE_ENTITY, "validation_failed", message) }

/// A JSON body. None at all counts as an empty one.
pub struct Body<T>(pub T);
impl<T: DeserializeOwned, S: Send + Sync> FromRequest<S> for Body<T> {
    type Rejection = Error;
    async fn from_request(request: Request, state: &S) -> Result<Self> {
        let bytes = Bytes::from_request(request, state).await.map_err(|_| Error::new(StatusCode::PAYLOAD_TOO_LARGE, "payload_too_large", "That is more than this address takes."))?;
        let read = if bytes.is_empty() { serde_json::from_slice(b"{}") } else { serde_json::from_slice(&bytes) };
        read.map(Self).map_err(|e| {
            // what was sent is not said back: it may be a password
            let text = e.to_string();
            let safe = if text.starts_with("missing field") || text.starts_with("unknown field") { text.split(" at line").next().unwrap_or_default().split(", expected").next().unwrap_or_default().to_owned() } else { "not what this address expects".into() };
            unprocessable(format!("The body could not be read: {safe}."))
        })
    }
}
/// `Some(None)` when a field was sent as null, `None` when it was not sent.
pub fn sent<'de, T: serde::Deserialize<'de>, D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Option<Option<T>>, D::Error> { serde::Deserialize::deserialize(d).map(Some) }

/// Which page of a list is asked for.
#[derive(serde::Deserialize, Default)]
pub struct Paging { page: Option<String>, per_page: Option<String> }
impl Paging {
    pub fn read(&self) -> (i64, i64) {
        let number = |v: &Option<String>, d: i64| v.as_deref().and_then(|v| v.parse::<i64>().ok()).unwrap_or(d);
        (number(&self.page, 1).clamp(1, 1_000_000), number(&self.per_page, 50).clamp(1, 200))
    }
}
