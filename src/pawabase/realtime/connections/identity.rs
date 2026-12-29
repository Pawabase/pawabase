//! Who is on a connection, and until when.
//!
//! A request is over in a moment, a connection may last for days. So the key and the token are
//! kept, and asked about again whenever the project's keys change.

use crate::engine::{
    App, Credential, Ctx, Error, Result,
    access::{CONNECTION_SECONDS, is_caller_key},
    keys::{AUDIENCE, STUDIO},
};
use ax1s_http::{HeaderMap, Uri, header::AUTHORIZATION};
use serde::Deserialize;
use serde_json::Value;

use crate::realtime::{connections::connection::Connection, state::Realtime};

/// As `crate::engine::keys`: clocks differ a little.
const LEEWAY_SECONDS: i64 = 10;

/// Who is on a connection, with what they showed to prove it.
#[derive(Clone)]
pub struct Identity {
    pub ctx: Ctx,
    pub(crate) key: Option<String>,
    pub(crate) token: Option<String>,
    /// Unix seconds; past it the connection is closed.
    pub until: Option<i64>,
}

/// The one claim that is read from every token.
#[derive(Deserialize)]
struct ExpiryClaim {
    exp: i64,
}

/// What a token of Studio's says.
#[derive(Deserialize)]
struct StudioClaims {
    sub: String,
    email: String,
    exp: i64,
}

impl Identity {
    /// `ctx` was worked out by the engine; the key and the token are kept to ask again whether
    /// they are still good.
    pub fn new(app: &App, ctx: Ctx, headers: &HeaderMap, uri: &Uri) -> Self {
        let query = |name: &str| {
            reqwest::Url::parse(&format!("http://x/?{}", uri.query()?))
                .ok()?
                .query_pairs()
                .find(|(k, v)| k == name && !v.is_empty())
                .map(|(_, v)| v.into_owned())
        };
        let key = headers
            .get("apikey")
            .and_then(|v| v.to_str().ok())
            .map(str::to_owned)
            .or_else(|| query("apikey"));
        let token = headers
            .get(AUTHORIZATION)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.split_once(' '))
            .map(|(_, t)| t.trim().to_owned())
            .or_else(|| query("access_token"))
            .or_else(|| query("token"));
        let studio = matches!(ctx.credential, Credential::Studio { .. });
        // Studio sends its token as the key too
        let (key, token) = if studio {
            (
                key.clone().filter(|k| k.starts_with("pb_")),
                token.or(key.filter(|k| !k.starts_with("pb_"))).or_else(|| query("ticket")),
            )
        } else {
            (key, token)
        };
        let audience = if studio { STUDIO } else { AUDIENCE };
        let until = token
            .as_ref()
            .and_then(|t| app.keys().check::<ExpiryClaim>(t, audience).ok())
            .map(|u| u.exp + LEEWAY_SECONDS);
        // a key does not say when it stops working, so the connection has to be opened again
        if token.as_deref().is_some_and(is_caller_key) {
            let until = Some(chrono::Utc::now().timestamp() + CONNECTION_SECONDS);
            return Self { ctx, key, token: None, until };
        }
        Self { ctx, key, token: token.filter(|_| until.is_some()), until }
    }

    /// The same connection with another token, or none.
    pub fn with(&self, app: &App, token: Option<&str>) -> Result<Self> {
        let keys = app.keys();
        let mut new = self.clone();
        new.ctx.caller = None;
        (new.token, new.until) = (token.map(str::to_owned), None);
        // whoever came with Studio's token alone is left with nothing
        if matches!(new.ctx.credential, Credential::Studio { .. }) {
            new.ctx.credential = match &self.key {
                Some(key) => {
                    keys.credential(key, &self.ctx.ip, &self.ctx.method, &self.ctx.path)?
                }
                None => Credential::None,
            };
        }
        if let Some(token) = token {
            if let Ok(studio) = keys.check::<StudioClaims>(token, STUDIO) {
                new.ctx.credential = Credential::Studio { id: studio.sub, email: studio.email };
                new.until = Some(studio.exp + LEEWAY_SECONDS);
            } else {
                new.ctx.caller = Some(keys.caller(token)?);
                new.until = Some(keys.check::<ExpiryClaim>(token, AUDIENCE)?.exp + LEEWAY_SECONDS);
            }
        }
        if new.ctx.credential == Credential::None {
            return Err(Error::unauthorized("An API key is needed.").code("missing_api_key"));
        }
        Ok(new)
    }

    /// Whether the token still counts. Asked when the project's keys were read again: that is
    /// when a session ends early.
    pub fn token_good(&self, app: &App) -> Result<()> {
        let Some(token) = &self.token else {
            return Ok(());
        };
        let audience = if matches!(self.ctx.credential, Credential::Studio { .. }) {
            STUDIO
        } else {
            AUDIENCE
        };
        app.keys().check::<ExpiryClaim>(token, audience).map(|_| ())
    }

    /// Whether the key still counts. A connection without one stays as it is.
    pub fn key_good(&self, app: &App) -> bool {
        self.key.as_ref().is_none_or(|key| {
            app.keys().credential(key, &self.ctx.ip, &self.ctx.method, &self.ctx.path).is_ok()
        })
    }

    /// Whether a server with a secret key, or Studio, is asking. Policies do not apply to them.
    pub fn service(&self) -> bool {
        self.ctx.is_service()
    }

    /// The id of the signed-in person.
    pub fn user_id(&self) -> Option<&str> {
        self.ctx.caller.as_ref().map(|c| c.id.as_str())
    }

    /// What policies see of whoever asks.
    pub fn policy(&self) -> Value {
        self.ctx.policy_context()
    }

    /// What is counted together: a person, wherever they are.
    pub fn person(&self) -> Option<String> {
        self.user_id().map(|id| format!("person:{id}"))
    }
}

impl Realtime {
    /// Another token on an open connection. When it is refused, the connection stays who it was.
    pub(crate) fn become_other(&self, conn: &Connection, token: Option<&str>) -> Result<()> {
        let who = conn
            .who()
            .with(&self.app, token.filter(|t| !t.is_empty()))
            .map_err(|error| error.code("invalid_token"))?;
        let person = who.person();
        if person != conn.who().person() {
            if let Some(person) = person.clone()
                && self.hub.count(conn, person, self.limits.per_person).is_err()
            {
                return Err(
                    Error::unavailable("Too many connections for this account.").code("capacity")
                );
            }
            self.hub.uncount(conn, |word| {
                word.starts_with("person:") && Some(word) != person.as_deref()
            });
        }
        conn.set_who(who);
        Ok(())
    }
}
