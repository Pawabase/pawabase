//! Tokens: what someone who signed in sends with every request.
//!
//! They are JSON Web Tokens signed with Ed25519. Everything about the person is in the token, so
//! checking one needs no database. The price is that a change (a new role, a removed permission)
//! shows when the token is next renewed; [`App::end_sessions`](crate::engine::App::end_sessions) is for
//! what cannot wait.

use std::{collections::HashMap, sync::MutexGuard};

use ax1s_auth::{Secret, SignedToken};
use serde::{Serialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};

use super::{AUDIENCE, Keys, STUDIO, cloud};
use crate::engine::{Caller, Error, Org, Result};

type Claims = Map<String, Value>;

/// Seconds a token is good past its end: clocks differ a little.
const LEEWAY: i64 = 10;
/// Seconds a token found good is not checked again.
const REMEMBERED: i64 = 60;
/// So many tokens are remembered before starting again.
const MOST_REMEMBERED: usize = 5_000;

impl Keys {
    /// Signs claims and gives back the token.
    pub fn sign(&self, claims: &impl Serialize) -> String {
        let (name, key) = &self.signer;
        let claims = serde_json::to_value(claims).unwrap_or_default();
        key.token(name, &claims).map(Secret::into_string).unwrap_or_default()
    }

    /// The claims of a token of ours for `audience`.
    ///
    /// The key says how it signs, and never the token, whose head anyone can write.
    ///
    /// # Errors
    ///
    /// A 401, with a code that says which of these it is: not a token of ours (`invalid_token`),
    /// ran out (`token_expired`), or its session was ended (`session_ended`).
    pub fn check<T: DeserializeOwned>(&self, token: &str, audience: &str) -> Result<T> {
        let bad = || Error::unauthorized("This token is not valid.").code("invalid_token");
        let token = SignedToken::read(token).map_err(|_| bad())?;
        if audience == STUDIO
            && let Some(key) = token.key().and_then(|name| self.cloud.get(name))
        {
            let claims = cloud::claims(&token, key).ok_or_else(bad)?;
            return serde_json::from_value(Value::Object(claims)).map_err(|_| bad());
        }
        let key = token.key().and_then(|name| self.public.get(name)).ok_or_else(bad)?;
        if !token.by(key) {
            return Err(bad());
        }
        // From here on the claims are ours.
        let claims: Claims = token.claims().map_err(|_| bad())?;
        if claims.get("aud").and_then(Value::as_str) != Some(audience) {
            return Err(bad());
        }
        let now = chrono::Utc::now().timestamp();
        let expires = claims.get("exp").and_then(Value::as_i64);
        if expires.is_none_or(|expires| expires + LEEWAY < now) {
            return Err(Error::unauthorized("This session's token ran out.").code("token_expired"));
        }
        if let Some(session) = claims.get("sid").and_then(Value::as_str)
            && self.revoked.contains_key(session)
        {
            return Err(Error::unauthorized("This session has ended.").code("session_ended"));
        }
        serde_json::from_value(Value::Object(claims)).map_err(|_| bad())
    }

    /// Who a person's token stands for.
    pub fn caller(&self, token: &str) -> Result<Caller> {
        let now = chrono::Utc::now().timestamp();
        if let Some((until, caller)) = self.remembered().get(token)
            && *until > now
        {
            return Ok(caller.clone());
        }
        let claims: Claims = self.check(token, AUDIENCE)?;
        let caller = caller_of(&claims);
        let expires = claims.get("exp").and_then(Value::as_i64).unwrap_or(0);
        let until = expires.min(now + REMEMBERED);

        let mut seen = self.remembered();
        if seen.len() >= MOST_REMEMBERED {
            seen.clear();
        }
        seen.insert(token.to_owned(), (until, caller.clone()));
        Ok(caller)
    }

    fn remembered(&self) -> MutexGuard<'_, HashMap<String, (i64, Caller)>> {
        self.seen.lock().unwrap_or_else(|error| error.into_inner())
    }

    /// The public halves as a JSON Web Key Set, for others who check our tokens.
    pub fn jwks(&self) -> Value {
        let keys: Vec<Value> =
            self.public.iter().filter_map(|(name, key)| key.to_jwk(name)).collect();
        json!({"keys": keys})
    }
}

/// A person's claims in a token that lives for `seconds`. `caller_of` is the opposite: what is
/// added to one belongs in the other.
pub fn issue(caller: &Caller, issuer: &str, seconds: i64) -> Value {
    let now = chrono::Utc::now().timestamp();
    let mut claims = json!({
        "iss": issuer,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + seconds,
        "sub": caller.id,
        "sid": caller.session,
        "kind": caller.kind,
        "email": caller.email,
        "roles": caller.roles,
        "perms": caller.permissions,
        "aal": caller.aal,
    });
    // Left out when there is none: a token is sent with every request, so it is kept small.
    if let Some(org) = &caller.org {
        claims["org_id"] = json!(org.id);
        claims["org"] = json!(org.slug);
        claims["org_role"] = json!(org.role);
        claims["org_perms"] = json!(org.permissions);
        claims["org_teams"] = json!(org.teams);
    }
    if !caller.claims.is_empty() {
        claims["claims"] = Value::Object(caller.claims.clone());
    }
    if !caller.profile.is_empty() {
        claims["profile"] = Value::Object(caller.profile.clone());
    }
    claims
}

fn caller_of(claims: &Claims) -> Caller {
    let text = |name: &str| claims.get(name).and_then(Value::as_str).map(str::to_owned);
    let list = |name: &str| -> Vec<String> {
        claims
            .get(name)
            .and_then(Value::as_array)
            .map(|items| items.iter().filter_map(Value::as_str).map(str::to_owned).collect())
            .unwrap_or_default()
    };
    let org = text("org_id").map(|id| Org {
        id,
        slug: text("org").unwrap_or_default(),
        role: text("org_role").unwrap_or_default(),
        permissions: list("org_perms"),
        teams: list("org_teams"),
    });
    Caller {
        kind: text("kind").unwrap_or_else(|| "user".into()),
        id: text("sub").unwrap_or_default(),
        email: text("email"),
        roles: list("roles"),
        permissions: list("perms"),
        org,
        aal: text("aal").unwrap_or_default(),
        session: text("sid").unwrap_or_default(),
        claims: claims.get("claims").and_then(Value::as_object).cloned().unwrap_or_default(),
        profile: claims.get("profile").and_then(Value::as_object).cloned().unwrap_or_default(),
    }
}
