//! What every handler works with: the application, and what sign-in keeps in memory beside it.

use std::{ops::Deref, sync::Arc};

use crate::engine::{App, settings::Settings};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use hmac::{Hmac, Mac};
use sha2::Sha256;

use crate::auth::{
    captcha,
    config::Config,
    keys::Known,
    oauth::Discovery,
    passwords::{Leaks, Passwords},
};

/// What this part keeps for as long as the server runs: how passwords are hashed, what
/// providers said about themselves, the settings, what bot protection counted, and whose keys were used a moment ago.
pub struct Auth {
    pub passwords: Passwords,
    pub leaks: Leaks,
    pub discovery: Discovery,
    pub config: Config,
    pub known: Known,
    pub captcha: captcha::State,
}

impl Auth {
    pub fn new(settings: &Settings) -> Self {
        Self {
            passwords: Passwords::default(),
            leaks: Leaks::new(settings),
            discovery: Discovery::new(settings),
            config: Config::default(),
            known: Known::default(),
            captcha: captcha::State::new(settings),
        }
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

impl Svc {
    /// Looks names up: at the servers the settings name, or those this computer uses.
    pub fn dns(&self) -> ax1s_dns::Result<ax1s_dns::Dns> {
        match self.app.settings.dns_servers.as_slice() {
            [] => ax1s_dns::Dns::system(),
            named => Ok(ax1s_dns::Dns::new(named.iter().copied())),
        }
    }

    /// A word only this server can work out from another one. `purpose` keeps its uses apart.
    pub fn derive(&self, purpose: &str, from: &str) -> String {
        let mut mac = Hmac::<Sha256>::new_from_slice(self.app.settings.secret.as_bytes())
            .expect("any length");
        mac.update(format!("auth {purpose}\0{from}").as_bytes());
        URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    }
}
