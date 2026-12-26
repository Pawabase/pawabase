//! The project's API keys, and the key pair its tokens are signed with. All of it is held in memory, so checking a request asks nobody.

use std::{collections::HashMap, sync::Mutex};
use anyhow::{Context, anyhow};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use deadpool_postgres::GenericClient;
use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use serde::{Serialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};
use crate::{Caller, Credential, Error, Org, Result, crypto::{Seal, sha256, word}, settings::Settings};

pub const AUDIENCE: &str = "pawabase";
pub const STUDIO: &str = "pawabase-studio";
/// Clocks differ a little.
const LEEWAY: i64 = 10;

pub struct Keys {
    api: HashMap<String, Credential>,
    signer: (String, SigningKey),
    public: HashMap<String, VerifyingKey>,
    revoked: HashMap<String, i64>,
    /// Tokens found good, and until when.
    seen: Mutex<HashMap<String, (i64, Caller)>>,
}

impl Keys {
    /// Makes what a new project needs: a key pair and one key of each kind.
    pub async fn first(client: &impl GenericClient, seal: &Seal, settings: &Settings) -> anyhow::Result<()> {
        if client.query_opt("SELECT 1 FROM pb.signing_keys WHERE retired_at IS NULL LIMIT 1", &[]).await?.is_none() { Self::rotate(client, seal).await?; }
        for (kind, given) in [("publishable", &settings.publishable_key), ("secret", &settings.secret_key)] {
            match given {
                Some(key) => { client.execute("INSERT INTO pb.api_keys (id, name, kind, hash, shown) VALUES ($1, 'From the settings', $2, $3, $4) ON CONFLICT (hash) DO NOTHING", &[&crate::id(), &kind, &sha256(key), &shown(kind, key)]).await?; }
                None => if client.query_opt("SELECT 1 FROM pb.api_keys WHERE kind = $1 LIMIT 1", &[&kind]).await?.is_none() {
                    let (_, key) = Self::make(client, "Default", kind, None).await?;
                    if kind == "publishable" { tracing::info!(key, "made the first publishable key"); } else { tracing::info!("made the first secret key; make one you can see in Studio"); }
                },
            }
        }
        Ok(())
    }
    pub async fn make(client: &impl GenericClient, name: &str, kind: &str, by: Option<&str>) -> Result<(String, String)> {
        let key = format!("{}{}", if kind == "secret" { "pb_sk_" } else { "pb_pk_" }, word(30));
        let id = crate::id();
        client.execute("INSERT INTO pb.api_keys (id, name, kind, hash, shown, created_by) VALUES ($1, $2, $3, $4, $5, $6)", &[&id, &name, &kind, &sha256(&key), &shown(kind, &key), &by]).await?;
        Ok((id, key))
    }
    /// A new key pair signs from now on. Tokens of the last one stay good until they run out.
    pub async fn rotate(client: &impl GenericClient, seal: &Seal) -> anyhow::Result<()> {
        let secret: [u8; 32] = rand::random();
        let pair = SigningKey::from_bytes(&secret);
        client.execute("UPDATE pb.signing_keys SET retired_at = now() WHERE retired_at IS NULL", &[]).await?;
        client.execute("INSERT INTO pb.signing_keys (kid, public, sealed) VALUES ($1, $2, $3)", &[&word(8), &B64.encode(pair.verifying_key().as_bytes()), &seal.seal("signing key", &secret)]).await?;
        Ok(())
    }
    pub async fn load(client: &impl GenericClient, seal: &Seal) -> anyhow::Result<Self> {
        let api = client.query("SELECT id, kind, hash FROM pb.api_keys WHERE revoked_at IS NULL", &[]).await?.iter().map(|row| {
            let (id, kind): (String, String) = (row.get(0), row.get(1));
            (row.get(2), if kind == "secret" { Credential::Secret { id } } else { Credential::Publishable { id } })
        }).collect();
        let (mut signer, mut public) = (None, HashMap::new());
        for row in client.query("SELECT kid, public, sealed, retired_at IS NULL FROM pb.signing_keys WHERE retired_at IS NULL OR retired_at > now() - interval '1 day' ORDER BY created_at", &[]).await? {
            let (kid, raw): (String, String) = (row.get(0), row.get(1));
            public.insert(kid.clone(), VerifyingKey::from_bytes(&B64.decode(raw)?.try_into().map_err(|_| anyhow!("a damaged signing key"))?)?);
            if row.get(3) { signer = Some((kid, SigningKey::from_bytes(&seal.open("signing key", row.get(2))?.try_into().map_err(|_| anyhow!("a damaged signing key"))?))); }
        }
        let revoked = client.query("SELECT session, extract(epoch FROM until)::bigint FROM pb.revoked WHERE until > now()", &[]).await?.iter().map(|r| (r.get(0), r.get(1))).collect();
        Ok(Self { api, signer: signer.context("no signing key")?, public, revoked, seen: Mutex::default() })
    }

    pub fn credential(&self, key: &str) -> Result<Credential> { self.api.get(&sha256(key)).cloned().ok_or_else(|| Error::unauthorized("This API key is not one of this project's.").code("invalid_api_key")) }

    pub fn sign(&self, claims: &impl Serialize) -> String {
        let part = |value: &Value| B64.encode(value.to_string());
        let body = format!("{}.{}", part(&json!({"alg": "EdDSA", "typ": "JWT", "kid": self.signer.0})), part(&serde_json::to_value(claims).unwrap_or_default()));
        format!("{body}.{}", B64.encode(self.signer.1.sign(body.as_bytes()).to_bytes()))
    }
    /// The claims of a token of ours for `audience`.
    pub fn check<T: DeserializeOwned>(&self, token: &str, audience: &str) -> Result<T> {
        let bad = || Error::unauthorized("This token is not valid.").code("invalid_token");
        let mut parts = token.rsplitn(2, '.');
        let (signature, body) = (parts.next().ok_or_else(bad)?, parts.next().ok_or_else(bad)?);
        let (head, claims) = body.split_once('.').ok_or_else(bad)?;
        let read = |part: &str| -> Option<Map<String, Value>> { serde_json::from_slice(&B64.decode(part).ok()?).ok() };
        let head = read(head).ok_or_else(bad)?;
        if head.get("alg").and_then(Value::as_str) != Some("EdDSA") { return Err(bad()); }
        let key = head.get("kid").and_then(Value::as_str).and_then(|kid| self.public.get(kid)).ok_or_else(bad)?;
        let signature = Signature::from_slice(&B64.decode(signature).map_err(|_| bad())?).map_err(|_| bad())?;
        key.verify_strict(body.as_bytes(), &signature).map_err(|_| bad())?;
        let claims = read(claims).ok_or_else(bad)?;
        if claims.get("aud").and_then(Value::as_str) != Some(audience) { return Err(bad()); }
        let now = chrono::Utc::now().timestamp();
        if claims.get("exp").and_then(Value::as_i64).is_none_or(|exp| exp + LEEWAY < now) { return Err(Error::unauthorized("This session's token ran out.").code("token_expired")); }
        if let Some(session) = claims.get("sid").and_then(Value::as_str) && self.revoked.contains_key(session) { return Err(Error::unauthorized("This session has ended.").code("session_ended")); }
        serde_json::from_value(Value::Object(claims)).map_err(|_| bad())
    }
    /// Who a person's token stands for.
    pub fn caller(&self, token: &str) -> Result<Caller> {
        let now = chrono::Utc::now().timestamp();
        if let Some((until, caller)) = self.seen.lock().unwrap_or_else(|e| e.into_inner()).get(token) && *until > now { return Ok(caller.clone()); }
        let claims: Map<String, Value> = self.check(token, AUDIENCE)?;
        let caller = caller_of(&claims);
        let mut seen = self.seen.lock().unwrap_or_else(|e| e.into_inner());
        if seen.len() >= 5_000 { seen.clear(); }
        seen.insert(token.to_owned(), (claims.get("exp").and_then(Value::as_i64).unwrap_or(0).min(now + 60), caller.clone()));
        Ok(caller)
    }
    /// The public halves, for others who check our tokens.
    pub fn jwks(&self) -> Value { json!({"keys": self.public.iter().map(|(kid, key)| json!({"kty": "OKP", "crv": "Ed25519", "use": "sig", "alg": "EdDSA", "kid": kid, "x": B64.encode(key.as_bytes())})).collect::<Vec<_>>()}) }
}
fn shown(kind: &str, key: &str) -> String { if kind == "publishable" { key.to_owned() } else { format!("{}…", key.chars().take(12).collect::<String>()) } }

/// A person's claims in a token. `issue` and `caller_of` are each other's opposite.
pub fn issue(caller: &Caller, issuer: &str, seconds: i64) -> Value {
    let now = chrono::Utc::now().timestamp();
    let mut claims = json!({"iss": issuer, "aud": AUDIENCE, "iat": now, "exp": now + seconds, "sub": caller.id, "sid": caller.session, "kind": caller.kind, "email": caller.email, "roles": caller.roles, "perms": caller.permissions, "aal": caller.aal});
    if let Some(org) = &caller.org { for (name, value) in [("org_id", json!(org.id)), ("org", json!(org.slug)), ("org_role", json!(org.role)), ("org_perms", json!(org.permissions)), ("org_teams", json!(org.teams))] { claims[name] = value; } }
    if !caller.claims.is_empty() { claims["claims"] = Value::Object(caller.claims.clone()); }
    claims
}
fn caller_of(claims: &Map<String, Value>) -> Caller {
    let text = |name: &str| claims.get(name).and_then(Value::as_str).map(str::to_owned);
    let list = |name: &str| claims.get(name).and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_str).map(str::to_owned).collect()).unwrap_or_default();
    Caller {
        kind: text("kind").unwrap_or_else(|| "user".into()), id: text("sub").unwrap_or_default(), email: text("email"), roles: list("roles"), permissions: list("perms"),
        org: text("org_id").map(|id| Org { id, slug: text("org").unwrap_or_default(), role: text("org_role").unwrap_or_default(), permissions: list("org_perms"), teams: list("org_teams") }),
        aal: text("aal").unwrap_or_default(), session: text("sid").unwrap_or_default(), claims: claims.get("claims").and_then(Value::as_object).cloned().unwrap_or_default(),
    }
}
