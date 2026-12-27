//! Keys, and getting new ones before they end.

use ax1s_core::{Error, Result};
use std::{
    env, fmt,
    pin::Pin,
    sync::Arc,
    time::{Duration, SystemTime},
};
use tokio::sync::Mutex;

/// What S3 knows you by.
#[derive(Clone)]
pub struct Credentials {
    pub(super) id: String,
    pub(super) secret: String,
    pub(super) session: Option<String>,
    pub(super) until: Option<SystemTime>,
}

impl Credentials {
    /// A key and its secret.
    pub fn new(id: impl Into<String>, secret: impl Into<String>) -> Self {
        Self { id: id.into(), secret: secret.into(), session: None, until: None }
    }

    /// The token that belongs to a key that works only for a while.
    pub fn session(mut self, token: impl Into<String>) -> Self {
        self.session = Some(token.into());
        self
    }

    /// When the key ends.
    pub fn until(mut self, time: SystemTime) -> Self {
        self.until = Some(time);
        self
    }

    fn lasts(&self, more: Duration) -> bool {
        self.until.is_none_or(|until| SystemTime::now() + more < until)
    }
}

/// Without the secrets.
impl fmt::Debug for Credentials {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Credentials({})", self.id)
    }
}

type Later = Pin<Box<dyn Future<Output = Result<Credentials>> + Send>>;

pub(super) struct Keys {
    ask: Option<Box<dyn Fn() -> Later + Send + Sync>>,
    kept: Mutex<Option<Arc<Credentials>>>,
}

impl Keys {
    pub fn fixed(credentials: Credentials) -> Self {
        Self { ask: None, kept: Mutex::new(Some(Arc::new(credentials))) }
    }

    pub fn asked<F, L>(ask: F) -> Self
    where
        F: Fn() -> L + Send + Sync + 'static,
        L: Future<Output = Result<Credentials>> + Send + 'static,
    {
        Self { ask: Some(Box::new(move || Box::pin(ask()))), kept: Mutex::default() }
    }

    pub fn env() -> Result<Self> {
        let read = |name| env::var(name).ok().filter(|text| !text.is_empty());
        let (Some(id), Some(secret)) = (read("AWS_ACCESS_KEY_ID"), read("AWS_SECRET_ACCESS_KEY"))
        else {
            return Err(Error::internal(
                "S3 needs a key. Say `.key(id, secret)`, or set AWS_ACCESS_KEY_ID and \
                 AWS_SECRET_ACCESS_KEY.",
            ));
        };
        let session = read("AWS_SESSION_TOKEN");
        Ok(Self::fixed(Credentials { session, ..Credentials::new(id, secret) }))
    }

    pub async fn get(&self) -> Result<Arc<Credentials>> {
        let mut kept = self.kept.lock().await;
        let Some(ask) = &self.ask else {
            return kept.clone().ok_or_else(|| Error::internal("S3 has no key."));
        };
        if let Some(keys) = &*kept
            && keys.lasts(Duration::from_secs(300))
        {
            return Ok(keys.clone());
        }
        match ask().await {
            Ok(new) => Ok(kept.insert(Arc::new(new)).clone()),
            // The old one still works for some minutes.
            Err(error) => match &*kept {
                Some(keys) if keys.lasts(Duration::from_secs(10)) => {
                    tracing::warn!("no new key for S3, so the old one is used: {error}");
                    Ok(keys.clone())
                }
                _ => Err(Error::unavailable("There is no key for the storage.").because(error)),
            },
        }
    }

    /// S3 says that this one has ended. Says whether there can be another.
    pub async fn ended(&self, old: &Arc<Credentials>) -> bool {
        let mut kept = self.kept.lock().await;
        if self.ask.is_some() && kept.as_ref().is_some_and(|keys| Arc::ptr_eq(keys, old)) {
            *kept = None;
        }
        self.ask.is_some()
    }
}
