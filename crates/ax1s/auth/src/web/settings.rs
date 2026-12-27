//! What [`Auth`](crate::Auth) is made of.

#[cfg(feature = "password")]
use crate::Passwords;
#[cfg(feature = "oauth")]
use crate::Provider;
use crate::{Key, SigningKey, Store};
use ax1s_core::IntoDuration;
use std::time::Duration;

/// What an [`Auth`](crate::Auth) is made of. [`settings!`](crate::settings) writes it, and says
/// what each means.
#[derive(Default)]
#[must_use]
pub struct Settings {
    pub(super) key: Option<Key>,
    pub(super) store: Option<Store>,
    pub(super) url: Option<String>,
    pub(super) name: Option<String>,
    pub(super) domain: Option<String>,
    pub(super) origins: Vec<String>,
    pub(super) stay: Option<Duration>,
    pub(super) idle: Option<Duration>,
    pub(super) cookie: Option<String>,
    pub(super) subdomains: bool,
    pub(super) ip_header: Option<String>,
    pub(super) api_keys: Option<String>,
    pub(super) signing: Option<SigningKey>,
    #[cfg(feature = "password")]
    pub(super) passwords: Option<Passwords>,
    #[cfg(feature = "oauth")]
    pub(super) providers: Vec<Provider>,
    #[cfg(feature = "oauth")]
    pub(super) callback: Option<String>,
}

macro_rules! texts {
    ($($(#[$doc:meta])* $name:ident;)*) => {$(
        $(#[$doc])*
        pub fn $name(mut self, $name: impl Into<String>) -> Self {
            self.$name = Some($name.into());
            self
        }
    )*};
}

impl Settings {
    /// The secret of the app.
    pub fn key(mut self, key: Key) -> Self {
        self.key = Some(key);
        self
    }

    /// Where everything is kept.
    pub fn store(mut self, store: Store) -> Self {
        self.store = Some(store);
        self
    }

    texts! {
        /// Where the app is.
        url;
        /// What people know it as.
        name;
        /// The domain of passkeys.
        domain;
        /// The name of the cookie.
        cookie;
        /// Which header has the address of the visitor.
        ip_header;
        /// What API keys begin with.
        api_keys;
    }

    /// Other sites whose pages may use the app with its cookie.
    pub fn origins<T: Into<String>>(mut self, origins: impl IntoIterator<Item = T>) -> Self {
        self.origins = origins.into_iter().map(Into::into).collect();
        self
    }

    /// How long someone stays signed in at most.
    #[track_caller]
    pub fn stay(mut self, time: impl IntoDuration) -> Self {
        self.stay = Some(time.into_duration());
        self
    }

    /// How long someone stays signed in without coming back.
    #[track_caller]
    pub fn idle(mut self, time: impl IntoDuration) -> Self {
        self.idle = Some(time.into_duration());
        self
    }

    /// Whether the cookie also goes to everything below the domain.
    pub fn subdomains(mut self, yes: bool) -> Self {
        self.subdomains = yes;
        self
    }

    /// What signs tokens.
    pub fn signing(mut self, key: SigningKey) -> Self {
        self.signing = Some(key);
        self
    }

    /// How passwords are kept.
    #[cfg(feature = "password")]
    pub fn passwords(mut self, passwords: Passwords) -> Self {
        self.passwords = Some(passwords);
        self
    }

    /// The services to sign in with.
    #[cfg(feature = "oauth")]
    pub fn providers(mut self, providers: impl IntoIterator<Item = Provider>) -> Self {
        self.providers = providers.into_iter().collect();
        self
    }

    /// The path where people come back from them.
    #[cfg(feature = "oauth")]
    pub fn callback(mut self, path: impl Into<String>) -> Self {
        self.callback = Some(path.into());
        self
    }
}

/// What [`Auth`](crate::Auth) is made of. What is misspelled does not compile.
///
/// | | | Without it |
/// | --- | --- | --- |
/// | `key: Key::env("APP_KEY")?` | the secret of the app | needed |
/// | `store: Store::db(&db).await?` | where everything is kept | needed |
/// | `url: "https://example.com"` | where people open the app | needed |
/// | `name: "Example"` | what they see in their phone | the domain |
/// | `domain: "example.com"` | passkeys are for this and all below | that of `url` |
/// | `origins: ["https://app.example.com"]` | other sites that may use the app | none |
/// | `stay: "30d"` | how long someone stays signed in | 30 days |
/// | `idle: "14d"` | and without coming back | 14 days |
/// | `cookie: "session"` | its name | `session` |
/// | `subdomains: true` | the cookie also goes to all below `domain` | no |
/// | `ip_header: "x-real-ip"` | where your proxy writes who comes | the connection |
/// | `api_keys: "acme"` | what API keys begin with | `key` |
/// | `signing: SigningKey::from_pem(…)?` | what signs tokens | a secret made from `key` |
/// | `passwords: Passwords::new().pepper(&key)` | how they are kept | Argon2id |
/// | `providers: [Provider::google(…)]` | services to sign in with | none |
/// | `callback: "/sign-in/callback"` | where people come back from them | the same |
#[macro_export]
macro_rules! settings {
    ($($name:ident: $value:expr),* $(,)?) => {
        <$crate::Settings as ::core::default::Default>::default()$(.$name($value))*
    };
}
