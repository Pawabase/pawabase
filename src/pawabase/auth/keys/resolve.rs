//! Whose key a request came with.

use ax1s_db::{Record, sql};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex, Weak},
    time::{Duration, Instant},
};

use super::{KEY_SESSION, machine, scopes::narrow};
use crate::auth::{
    orgs::{Access, Which},
    service::{Auth, Svc},
    users::User,
};
use crate::engine::{App, Caller, Error, Result, access::Resolve, crypto::sha256};

/// What servers tell each other when keys changed.
pub const CHANGED: &str = "auth_keys";
/// How long an answer is remembered. A key is taken back at once; a new role shows after this.
const REMEMBERED: Duration = Duration::from_secs(30);
/// So many are remembered before starting again.
const MOST_REMEMBERED: usize = 5_000;
/// So many wrong keys a minute from one address, before it has to wait.
const WRONG_A_MINUTE: u32 = 30;

/// Keys found good a moment ago, by their hash.
#[derive(Default)]
pub struct Known(Mutex<HashMap<String, (Instant, Caller)>>);

impl Known {
    pub fn forget(&self) {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }

    fn get(&self, hash: &str) -> Option<Caller> {
        let held = self.0.lock().unwrap_or_else(|e| e.into_inner());
        let (since, caller) = held.get(hash)?;
        (since.elapsed() < REMEMBERED).then(|| caller.clone())
    }

    fn put(&self, hash: String, caller: Caller) {
        let mut held = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if held.len() >= MOST_REMEMBERED {
            held.clear();
        }
        held.insert(hash, (Instant::now(), caller));
    }
}

/// What the engine asks. The project is not held on to: it holds this.
pub struct Resolver {
    app: Weak<App>,
    auth: Arc<Auth>,
}

impl Resolver {
    /// Starts answering, and listens for keys that change on other servers.
    pub fn start(svc: &Svc) -> Arc<Self> {
        let (auth, mut news) = (Arc::downgrade(&svc.auth), svc.app.news.subscribe());
        tokio::spawn(async move {
            use tokio::sync::broadcast::error::RecvError;
            loop {
                let word = match news.recv().await {
                    Ok(word) => word,
                    // some were missed, and this may have been among them
                    Err(RecvError::Lagged(_)) => String::new(),
                    Err(RecvError::Closed) => return,
                };
                let Some(auth) = auth.upgrade() else { return };
                if word.is_empty() || word == CHANGED {
                    auth.known.forget();
                }
            }
        });
        Arc::new(Self { app: Arc::downgrade(&svc.app), auth: svc.auth.clone() })
    }
}

/// The one answer to every key that does not work. Why stays unsaid.
fn no_good() -> Error {
    Error::unauthorized("This API key does not work.").code("invalid_api_key")
}

#[async_trait::async_trait]
impl Resolve for Resolver {
    async fn caller(&self, key: &str, ip: &str) -> Result<Caller> {
        let hash = sha256(key);
        if let Some(caller) = self.auth.known.get(&hash) {
            return Ok(caller);
        }
        let app = self.app.upgrade().ok_or_else(no_good)?;
        let svc = Svc { app, auth: self.auth.clone() };
        match svc.caller_of_key(&hash, ip).await {
            Ok((caller, _)) => {
                self.auth.known.put(hash, caller.clone());
                Ok(caller)
            }
            Err(error) => {
                svc.most("wrong-key", ip, WRONG_A_MINUTE, Duration::from_secs(60))?;
                Err(error)
            }
        }
    }
}

impl Svc {
    /// Whom the key with this hash stands for, and the machine's id when it is one.
    pub async fn caller_of_key(&self, hash: &str, ip: &str) -> Result<(Caller, Option<String>)> {
        let settings = self.settings().await?;
        let db = &self.app.db;
        let row = db
            .maybe::<Record>(sql!(
                "UPDATE auth.keys SET last_used_at = now(), last_ip = {ip} \
                    WHERE hash = {hash} AND revoked_at IS NULL \
                    AND (expires_at IS NULL OR expires_at > now()) \
                    RETURNING id, user_id, machine_id, scopes, org_id"
            ))
            .await?
            .ok_or_else(no_good)?;
        let (id, scopes): (String, Vec<String>) = (row.get(0), row.get(3));
        if let Some(of) = row.get::<_, Option<String>>(2) {
            let machine = machine(db, &of).await?;
            if !settings.machines.enabled || machine.disabled_at.is_some() {
                return Err(no_good());
            }
            return Ok((machine.caller(db, &settings.orgs, &id, &scopes).await?, Some(of)));
        }
        let user: Option<String> = row.get(1);
        let user = User::by_id(db, &user.unwrap_or_default()).await?.ok_or_else(no_good)?;
        if !settings.api_keys.enabled || user.blocked_at.is_some() {
            return Err(no_good());
        }
        let mut caller = user.caller(&format!("{KEY_SESSION}{id}"), "aal1");
        if let Some(org) = row.get::<_, Option<i64>>(4) {
            let access = Access::find(db, &settings.orgs, Which::Id(org), &user.id)
                .await?
                .ok_or_else(no_good)?;
            access.usable("aal1")?;
            caller.org = Some(access.claims());
        }
        if !scopes.is_empty() {
            caller.permissions = narrow(&caller.permissions, &scopes);
            // a policy that asks for a role would look past the limits
            caller.roles.clear();
            if let Some(org) = &mut caller.org {
                org.permissions = narrow(&org.permissions, &scopes);
                org.role.clear();
            }
        }
        self.seen_this_month(&user.id).await?;
        Ok((caller, None))
    }
}
