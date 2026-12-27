//! What every handler works with: the application, and what sign-in keeps in memory beside it.

use std::{ops::Deref, sync::Arc};

use crate::engine::{App, Error, Result, settings::Settings};
use axum::{extract::FromRequestParts, http::request::Parts};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use hmac::{Hmac, Mac};
use sha2::Sha256;

use crate::auth::{config::Config, oauth::Discovery, passwords::Passwords};

/// What this part keeps for as long as the server runs: the threads that hash passwords, what
/// providers said about themselves, and the settings.
pub struct Auth {
    pub passwords: Passwords,
    pub discovery: Discovery,
    pub config: Config,
}

impl Auth {
    /// Starts the password threads. Fails when the system gives no threads.
    pub fn new(settings: &Settings) -> anyhow::Result<Self> {
        Ok(Self {
            passwords: Passwords::new()?,
            discovery: Discovery::new(settings),
            config: Config::default(),
        })
    }
}

/// The project and this part of it. Handlers ask for it as an argument. It is cheap to clone, and
/// [`Auth`] is reached through it directly.
///
/// Each feature adds its own methods to it in its own module.
#[derive(Clone)]
pub struct Svc {
    pub app: Arc<App>,
    pub auth: Arc<Auth>,
}

impl Deref for Svc {
    type Target = Auth;
    fn deref(&self) -> &Auth {
        &self.auth
    }
}

impl FromRequestParts<Arc<App>> for Svc {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Arc<App>) -> Result<Self> {
        Ok(Self {
            app: app.clone(),
            auth: parts
                .extensions
                .get::<Arc<Auth>>()
                .cloned()
                .ok_or_else(|| Error::internal("auth is not installed"))?,
        })
    }
}

impl Svc {
    /// A word only this server can work out from another one. `purpose` keeps its uses apart.
    pub fn derive(&self, purpose: &str, from: &str) -> String {
        let mut mac = Hmac::<Sha256>::new_from_slice(self.app.settings.secret.as_bytes())
            .expect("any length");
        mac.update(format!("auth {purpose}\0{from}").as_bytes());
        URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    }
}
