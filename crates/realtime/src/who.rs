//! Who is on a connection, and until when.

use axum::http::{HeaderMap, Uri, header::AUTHORIZATION};
use kernel::{App, Credential, Ctx, Error, Result, keys::{AUDIENCE, STUDIO}};
use serde::Deserialize;
use serde_json::Value;

/// As `kernel::keys`: clocks differ a little.
const LEEWAY: i64 = 10;

#[derive(Clone)]
pub struct Who { pub ctx: Ctx, key: Option<String>, token: Option<String>, /// Unix seconds; past it the connection is closed.
    pub until: Option<i64> }

#[derive(Deserialize)] struct Until { exp: i64 }
#[derive(Deserialize)] struct Studio { sub: String, email: String, exp: i64 }

impl Who {
    /// `ctx` was worked out by the kernel; the key and the token are kept to ask again whether they are still good.
    pub fn new(app: &App, ctx: Ctx, headers: &HeaderMap, uri: &Uri) -> Self {
        let query = |name: &str| reqwest::Url::parse(&format!("http://x/?{}", uri.query()?)).ok()?.query_pairs().find(|(k, v)| k == name && !v.is_empty()).map(|(_, v)| v.into_owned());
        let key = headers.get("apikey").and_then(|v| v.to_str().ok()).map(str::to_owned).or_else(|| query("apikey"));
        let token = headers.get(AUTHORIZATION).and_then(|v| v.to_str().ok()).and_then(|v| v.split_once(' ')).map(|(_, t)| t.trim().to_owned()).or_else(|| query("access_token")).or_else(|| query("token"));
        let studio = matches!(ctx.credential, Credential::Studio { .. });
        // Studio sends its token as the key too
        let (key, token) = if studio { (key.clone().filter(|k| k.starts_with("pb_")), token.or(key.filter(|k| !k.starts_with("pb_"))).or_else(|| query("ticket"))) } else { (key, token) };
        let audience = if studio { STUDIO } else { AUDIENCE };
        let until = token.as_ref().and_then(|t| app.keys().check::<Until>(t, audience).ok()).map(|u| u.exp + LEEWAY);
        Self { ctx, key, token: token.filter(|_| until.is_some()), until }
    }
    /// The same connection with another token, or none.
    pub fn with(&self, app: &App, token: Option<&str>) -> Result<Self> {
        let keys = app.keys();
        let mut new = self.clone();
        new.ctx.caller = None;
        (new.token, new.until) = (token.map(str::to_owned), None);
        // whoever came with Studio's token alone is left with nothing
        if matches!(new.ctx.credential, Credential::Studio { .. }) { new.ctx.credential = match &self.key { Some(key) => keys.credential(key, &self.ctx.ip, &self.ctx.method, &self.ctx.path)?, None => Credential::None }; }
        if let Some(token) = token {
            if let Ok(studio) = keys.check::<Studio>(token, STUDIO) {
                new.ctx.credential = Credential::Studio { id: studio.sub, email: studio.email };
                new.until = Some(studio.exp + LEEWAY);
            } else {
                new.ctx.caller = Some(keys.caller(token)?);
                new.until = Some(keys.check::<Until>(token, AUDIENCE)?.exp + LEEWAY);
            }
        }
        if new.ctx.credential == Credential::None { return Err(Error::unauthorized("An API key is needed.").code("missing_api_key")); }
        Ok(new)
    }
    /// Whether the token still counts. Asked when the project's keys were read again: that is when a session ends early.
    pub fn token_good(&self, app: &App) -> Result<()> {
        let Some(token) = &self.token else { return Ok(()) };
        let audience = if matches!(self.ctx.credential, Credential::Studio { .. }) { STUDIO } else { AUDIENCE };
        app.keys().check::<Until>(token, audience).map(|_| ())
    }
    pub fn key_good(&self, app: &App) -> bool { self.key.as_ref().is_none_or(|key| app.keys().credential(key, &self.ctx.ip, &self.ctx.method, &self.ctx.path).is_ok()) }
    pub fn service(&self) -> bool { self.ctx.is_service() }
    pub fn user_id(&self) -> Option<&str> { self.ctx.caller.as_ref().map(|c| c.id.as_str()) }
    pub fn policy(&self) -> Value { self.ctx.policy_context() }
    /// What is counted together: a person, wherever they are.
    pub fn person(&self) -> Option<String> { self.user_id().map(|id| format!("person:{id}")) }
}
