//! Opening Studio from Pawabase Cloud.
//!
//! People sign in to Cloud, not here. Cloud has a key pair for each project it hosts, and signs a
//! token that lasts minutes for whoever may open the project. This server knows the public half.

use std::collections::HashMap;

use anyhow::anyhow;
use ax1s_auth::{PublicKey, SignedToken};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as BASE64};
use serde_json::{Map, Value, json};

use crate::engine::{Error, Result};

/// The longest such a token may still last, in seconds. Cloud signs keys that live for years with
/// the same pair, and those are not for Studio.
const LONGEST: i64 = 60 * 60;
/// Seconds two clocks may differ.
const LEEWAY: i64 = 10;

/// The keys in the settings, by name.
pub fn read(given: &[String]) -> Result<HashMap<String, PublicKey>> {
    given
        .iter()
        .map(|one| {
            let (name, key) = one.split_once(':')?;
            let key = BASE64.decode(key.trim_end_matches('=')).ok()?;
            Some((name.to_owned(), PublicKey::from_ed25519(&key)?))
        })
        .collect::<Option<_>>()
        .ok_or_else(|| Error::internal(anyhow!("CLOUD_KEYS: each is a name, a colon and a key")))
}

/// What a token of Cloud's says, as one of Studio's own would say it. `None` when it is not good.
pub fn claims(token: &SignedToken<'_>, key: &PublicKey) -> Option<Map<String, Value>> {
    if !token.by(key) {
        return None;
    }
    let claims: Map<String, Value> = token.claims().ok()?;
    let number = |name: &str| claims.get(name).and_then(Value::as_i64);
    let who = claims.get("sub").and_then(Value::as_str).unwrap_or("Pawabase Cloud");
    let (now, until) = (chrono::Utc::now().timestamp(), number("exp")?);
    let good = claims.get("role").and_then(Value::as_str) == Some("service_role")
        && !who.starts_with("service:")
        && number("nbf").is_none_or(|from| from <= now + LEEWAY)
        && until + LEEWAY >= now
        && until <= now + LONGEST;
    let as_ours = json!({"sub": who, "email": who, "exp": until});
    good.then(|| as_ours.as_object().cloned()).flatten()
}

#[cfg(test)]
mod tests {
    use super::*;
    use ax1s_auth::SigningKey;

    #[test]
    fn only_a_short_token_for_a_person_opens_studio() {
        let cloud = SigningKey::from_ed25519(&[7; 32]);
        let public = cloud.public().to_jwk("k1").unwrap()["x"].as_str().unwrap().to_owned();
        let keys = read(&[format!("k1:{public}")]).unwrap();
        let now = chrono::Utc::now().timestamp();
        let opens = |signer: &SigningKey, said: Value| {
            let token = signer.token("k1", &said).unwrap().into_string();
            claims(&SignedToken::read(&token).unwrap(), &keys["k1"]).is_some()
        };
        let said = |role: &str, sub: &str, seconds: i64| json!({"role": role, "sub": sub, "exp": now + seconds});

        assert!(opens(&cloud, said("service_role", "ada@example.com", 600)));
        assert!(!opens(&cloud, said("service_role", "ada@example.com", -60)), "ran out");
        assert!(!opens(&cloud, said("service_role", "ada@example.com", 86_400)), "lasts too long");
        assert!(!opens(&cloud, said("anon", "web", 600)), "a key for browsers");
        assert!(!opens(&cloud, said("service_role", "service:logs", 600)), "a service");
        let other = SigningKey::from_ed25519(&[8; 32]);
        assert!(!opens(&other, said("service_role", "ada@example.com", 600)), "another's key");
        assert!(read(&["nonsense".into()]).is_err());
    }
}
