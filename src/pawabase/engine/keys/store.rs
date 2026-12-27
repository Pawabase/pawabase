//! Keys in the database: making the first ones, making more, and reading them all.

use ax1s_auth::{PublicKey, SigningKey};
use ax1s_db::{Executor, Record, sql};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
};

use anyhow::{Context, anyhow};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as BASE64};
use serde_json::json;

use super::{Keys, Rules, cloud};
use crate::engine::{
    Credential, Error, Result,
    crypto::{Seal, sha256, word},
    settings::Settings,
};

/// What the private half of a key pair is sealed as.
const SEALED_AS: &str = "signing key";
/// How much of a secret key is shown, to tell it from others.
const SHOWN: usize = 12;

/// What may be shown of a key. A publishable one is in every app anyway, so all of it.
fn shown(kind: &str, key: &str) -> String {
    if kind == "publishable" {
        key.to_owned()
    } else {
        format!("{}…", key.chars().take(SHOWN).collect::<String>())
    }
}

impl Keys {
    /// Makes what a new project needs: a key pair and one key of each kind.
    ///
    /// Keys given in the settings are used instead, and added when they are not there yet.
    pub async fn first(
        db: &dyn Executor,
        seal: &Seal,
        settings: &Settings,
    ) -> crate::engine::Result<()> {
        let signing = db
            .maybe::<Record>(sql!("SELECT 1 FROM pb.signing_keys WHERE retired_at IS NULL LIMIT 1"))
            .await?;
        if signing.is_none() {
            Self::rotate(db, seal).await?;
        }
        let kinds = [("publishable", &settings.publishable_key), ("secret", &settings.secret_key)];
        for (kind, given) in kinds {
            match given {
                Some(key) => Self::add_given(db, kind, key).await?,
                None => Self::add_first(db, kind).await?,
            }
        }
        Ok(())
    }

    async fn add_given(db: &dyn Executor, kind: &str, key: &str) -> crate::engine::Result<()> {
        db
            .run(sql!("INSERT INTO pb.api_keys (id, name, kind, hash, shown)
                VALUES ({crate::engine::id()}, 'From the settings', {kind}, {sha256(key)}, {shown(kind, key)}) ON CONFLICT (hash) DO NOTHING"))
            .await?;
        Ok(())
    }

    async fn add_first(db: &dyn Executor, kind: &str) -> crate::engine::Result<()> {
        let there = db
            .maybe::<Record>(sql!("SELECT 1 FROM pb.api_keys WHERE kind = {kind} LIMIT 1"))
            .await?;
        if there.is_some() {
            return Ok(());
        }
        let (_, key) = Self::make(db, "Default", kind, None).await?;
        // A secret key is never written to a log.
        if kind == "publishable" {
            tracing::info!(key, "made the first publishable key");
        } else {
            tracing::info!("made the first secret key; make one you can see in Studio");
        }
        Ok(())
    }

    /// Makes a key and gives back its id and the key itself, which is kept nowhere: whoever gets
    /// it here is the only one who will.
    ///
    /// `kind` is `publishable` or `secret`. Call [`App::changed`](crate::engine::App::changed) afterwards.
    pub async fn make(
        db: &dyn Executor,
        name: &str,
        kind: &str,
        by: Option<&str>,
    ) -> Result<(String, String)> {
        let prefix = if kind == "secret" { "pb_sk_" } else { "pb_pk_" };
        let key = format!("{prefix}{}", word(30));
        let id = crate::engine::id();
        db.run(sql!(
            "INSERT INTO pb.api_keys (id, name, kind, hash, shown, created_by)
                VALUES ({id}, {name}, {kind}, {sha256(&key)}, {shown(kind, &key)}, {by})"
        ))
        .await?;
        Ok((id, key))
    }

    /// Makes a new key pair, which signs from now on. Tokens of the last one stay good until they
    /// run out.
    pub async fn rotate(db: &dyn Executor, seal: &Seal) -> crate::engine::Result<()> {
        let secret: [u8; 32] = rand::random();
        let pair = SigningKey::from_ed25519(&secret);
        let public = pair.public().to_jwk("").unwrap_or_default();
        let public = public["x"].as_str().unwrap_or_default();
        db.run(sql!("UPDATE pb.signing_keys SET retired_at = now() WHERE retired_at IS NULL"))
            .await?;
        db
            .run(sql!("INSERT INTO pb.signing_keys (kid, public, sealed) VALUES ({word(8)}, {public}, {seal.seal(SEALED_AS, &secret)})"))
            .await?;
        Ok(())
    }

    /// Reads everything that is held in memory.
    ///
    /// # Errors
    ///
    /// Also when the key pair cannot be opened, which means `PAWABASE_SECRET` is not the one it was
    /// sealed with.
    pub async fn load(
        db: &dyn Executor,
        seal: &Seal,
        settings: &Settings,
    ) -> crate::engine::Result<Self> {
        let (signer, public) = load_signing(db, seal).await?;
        Ok(Self {
            api: load_api(db).await?,
            gate: setting(db, "gate")
                .await?
                .and_then(|value| serde_json::from_value(value).ok())
                .unwrap_or_default(),
            values: Arc::new(setting(db, "values").await?.unwrap_or_else(|| json!({}))),
            signer,
            public,
            cloud: cloud::read(&settings.cloud_keys)?,
            revoked: load_revoked(db).await?,
            seen: Mutex::default(),
        })
    }
}

async fn setting(
    db: &dyn Executor,
    name: &str,
) -> crate::engine::Result<Option<serde_json::Value>> {
    let row = db.maybe::<Record>(sql!("SELECT value FROM pb.settings WHERE name = {name}")).await?;
    Ok(row.map(|row| row.get(0)))
}

async fn load_api(
    db: &dyn Executor,
) -> crate::engine::Result<HashMap<String, (Credential, Rules)>> {
    // A key revoked in the future still works: that is how one is replaced without a gap.
    let rows = db
        .all::<Record>(sql!(
            "SELECT id, kind, hash, least(expires_at, revoked_at), allowed_ips, allowed_routes,
                scopes
            FROM pb.api_keys WHERE revoked_at IS NULL OR revoked_at > now()"
        ))
        .await?;
    Ok(rows
        .iter()
        .map(|row| {
            let (id, kind): (String, String) = (row.get(0), row.get(1));
            let credential = if kind == "secret" {
                Credential::Secret { id }
            } else {
                Credential::Publishable { id }
            };
            let rules = Rules {
                until: row.get(3),
                ips: row.get(4),
                routes: row.get(5),
                scopes: row.get(6),
            };
            (row.get(2), (credential, rules))
        })
        .collect())
}

type Signing = ((String, SigningKey), HashMap<String, PublicKey>);

/// What signs, and what checks: the pair in use and those of the last day, whose tokens may still
/// be around.
async fn load_signing(db: &dyn Executor, seal: &Seal) -> crate::engine::Result<Signing> {
    let damaged = || anyhow!("a damaged signing key");
    let rows = db
        .all::<Record>(sql!(
            "SELECT kid, public, sealed, retired_at IS NULL FROM pb.signing_keys
            WHERE retired_at IS NULL OR retired_at > now() - interval '1 day'
            ORDER BY created_at"
        ))
        .await?;
    let mut signer = None;
    let mut public = HashMap::new();
    for row in rows {
        let (name, encoded): (String, String) = (row.get(0), row.get(1));
        let bytes = BASE64.decode(encoded).map_err(Error::internal)?;
        public.insert(name.clone(), PublicKey::from_ed25519(&bytes).ok_or_else(damaged)?);
        if row.get(3) {
            let secret: [u8; 32] = seal
                .open(SEALED_AS, &row.get::<_, Vec<u8>>(2))?
                .try_into()
                .map_err(|_| damaged())?;
            signer = Some((name, SigningKey::from_ed25519(&secret)));
        }
    }
    Ok((signer.context("no signing key")?, public))
}

async fn load_revoked(db: &dyn Executor) -> crate::engine::Result<HashMap<String, i64>> {
    let rows = db
        .all::<Record>(sql!(
            "SELECT session, extract(epoch FROM until)::bigint FROM pb.revoked
            WHERE until > now()"
        ))
        .await?;
    Ok(rows.iter().map(|row| (row.get(0), row.get(1))).collect())
}
