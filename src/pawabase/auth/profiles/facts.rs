//! Filling a profile in for one person.

use serde_json::{Map, Value, json};

use super::profile::{Kind, TokenProfile};
use crate::auth::{orgs::Access, service::unprocessable, users::User};
use crate::engine::{Error, Result};

/// Everything a claim can come from, about one person at work in one organization or none.
pub fn facts(user: &User, org: Option<&Access>, aal: &str) -> Value {
    json!({
        "user": {
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "avatar_url": user.avatar_url,
            "email_verified": user.email_verified_at.is_some(),
            "app_metadata": user.app_metadata,
        },
        "organization": org.map(|o| json!({
            "id": o.org.id.to_string(),
            "slug": o.org.slug,
            "app_metadata": o.org.app_metadata,
        })),
        "membership": org.map(|o| json!({
            "role": o.role,
            "permissions": o.permissions,
            "teams": o.teams,
        })),
        "roles": user.roles,
        "permissions": user.permissions,
        "session": {"aal": aal},
    })
}

/// Who signed it, as the token says.
fn issuer(public_url: &str) -> String {
    format!("{public_url}/auth/v1/token-profiles")
}

/// The whole of a token: the profile's claims, and ours over them.
pub fn claims(
    profile: &TokenProfile,
    facts: &Value,
    public_url: &str,
    user: &str,
    session: &str,
) -> Result<Value> {
    let mut all = Map::new();
    for claim in &profile.claims {
        let value = match claim.kind {
            Kind::Value => claim.value.clone(),
            Kind::Source => match claim.source.split('.').fold(facts, |at, part| &at[part]) {
                Value::Null => claim.fallback.clone(),
                found => found.clone(),
            },
        };
        if value.is_null() && claim.required {
            return Err(unprocessable(format!("There is nothing for the claim {}.", claim.name))
                .code("claim_missing"));
        }
        all.insert(claim.name.clone(), value);
    }
    if Value::Object(all.clone()).to_string().len() > 8 << 10 {
        return Err(Error::conflict("These claims take more than 8 KB.").code("token_too_large"));
    }
    let now = chrono::Utc::now().timestamp();
    for (name, value) in [
        ("sub", json!(user)),
        ("iss", json!(issuer(public_url))),
        ("aud", json!(profile.audience)),
        ("iat", json!(now)),
        ("nbf", json!(now)),
        ("exp", json!(now + profile.ttl)),
        ("jti", json!(crate::engine::id())),
        ("sid", json!(session)),
        ("typ", json!("integration")),
        ("profile", json!(profile.name)),
        ("aal", facts["session"]["aal"].clone()),
    ] {
        all.insert(name.into(), value);
    }
    Ok(Value::Object(all))
}
