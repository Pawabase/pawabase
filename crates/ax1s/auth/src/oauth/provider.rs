//! The services one can sign in with.

use crate::SigningKey;
use ax1s_core::Result;

/// A service to sign in with, and the id and secret it gave you.
///
/// Tell it to send people back to `https://your-app/…/callback`, the address that you give to
/// [`OAuth::new`](crate::OAuth::new).
#[derive(Clone)]
pub struct Provider {
    pub(super) name: String,
    pub(super) id: String,
    pub(super) secret: ClientSecret,
    pub(super) scopes: Vec<String>,
    pub(super) kind: Kind,
    /// More for the address where people are sent.
    pub(super) more: Vec<(String, String)>,
    /// It comes back with a form instead of a link.
    pub(super) form: bool,
    /// The id and secret go in a header instead of the form.
    pub(super) basic: bool,
}

#[derive(Clone)]
pub(super) enum ClientSecret {
    None,
    Text(String),
    /// Apple wants one that we sign ourselves.
    Apple {
        team: String,
        key_id: String,
        key: SigningKey,
    },
}

#[derive(Clone)]
pub(super) enum Kind {
    /// Says itself where everything is, and signs who came (OpenID Connect).
    Open { issuer: String },
    /// Is asked who came.
    Asked { authorize: String, token: String, about: String, read: Read },
}

/// How to read what a service says about someone.
#[derive(Clone, Copy, PartialEq)]
pub(super) enum Read {
    GitHub,
    Discord,
    Facebook,
    X,
    Spotify,
    /// The names that OpenID Connect uses.
    Usual,
}

macro_rules! open {
    ($($(#[$doc:meta])* $name:ident: $issuer:expr, $scopes:expr;)*) => {$(
        $(#[$doc])*
        pub fn $name(id: impl Into<String>, secret: impl Into<String>) -> Self {
            Self::open(stringify!($name), $issuer, id, secret).scopes($scopes)
        }
    )*};
}

macro_rules! asked {
    ($($(#[$doc:meta])* $name:ident: $read:ident, $authorize:expr, $token:expr, $about:expr,
        $scopes:expr;)*) => {$(
        $(#[$doc])*
        pub fn $name(id: impl Into<String>, secret: impl Into<String>) -> Self {
            let mut one = Self::custom(stringify!($name), $authorize, $token, $about, id, secret);
            if let Kind::Asked { read, .. } = &mut one.kind {
                *read = Read::$read;
            }
            one.scopes($scopes)
        }
    )*};
}

impl Provider {
    fn base(name: &str, id: impl Into<String>, secret: impl Into<String>, kind: Kind) -> Self {
        let secret = Some(secret.into()).filter(|secret| !secret.is_empty());
        Self {
            name: name.into(),
            id: id.into(),
            secret: secret.map_or(ClientSecret::None, ClientSecret::Text),
            scopes: Vec::new(),
            kind,
            more: Vec::new(),
            form: false,
            basic: false,
        }
    }

    /// Any service with OpenID Connect, by its address: Keycloak, Auth0, Okta, Zitadel, your
    /// company's. Everything else it says itself.
    pub fn open(
        name: &str,
        issuer: &str,
        id: impl Into<String>,
        secret: impl Into<String>,
    ) -> Self {
        let kind = Kind::Open { issuer: issuer.into() };
        Self::base(name, id, secret, kind).scopes(["openid", "email", "profile"])
    }

    /// Any other service with OAuth 2: where people go, where codes are exchanged, and where it
    /// says who came.
    pub fn custom(
        name: &str,
        authorize: &str,
        token: &str,
        about: &str,
        id: impl Into<String>,
        secret: impl Into<String>,
    ) -> Self {
        let kind = Kind::Asked {
            authorize: authorize.into(),
            token: token.into(),
            about: about.into(),
            read: Read::Usual,
        };
        Self::base(name, id, secret, kind)
    }

    open! {
        /// Google.
        google: "https://accounts.google.com", ["openid", "email", "profile"];
        /// GitLab.com. For your own, use [`Provider::open`] with its address.
        gitlab: "https://gitlab.com", ["openid", "email", "profile"];
        /// LinkedIn.
        linkedin: "https://www.linkedin.com/oauth", ["openid", "email", "profile"];
        /// Slack.
        slack: "https://slack.com", ["openid", "email", "profile"];
    }

    asked! {
        /// GitHub.
        github: GitHub, "https://github.com/login/oauth/authorize",
            "https://github.com/login/oauth/access_token", "https://api.github.com/user",
            ["read:user", "user:email"];
        /// Discord.
        discord: Discord, "https://discord.com/oauth2/authorize",
            "https://discord.com/api/oauth2/token", "https://discord.com/api/users/@me",
            ["identify", "email"];
        /// Facebook. It does not say whether an e-mail address was checked.
        facebook: Facebook, "https://www.facebook.com/v21.0/dialog/oauth",
            "https://graph.facebook.com/v21.0/oauth/access_token",
            "https://graph.facebook.com/v21.0/me?fields=id,name,email,picture.type(large)",
            ["email", "public_profile"];
        /// Spotify. It does not say whether an e-mail address was checked.
        spotify: Spotify, "https://accounts.spotify.com/authorize",
            "https://accounts.spotify.com/api/token", "https://api.spotify.com/v1/me",
            ["user-read-email"];
    }

    /// X. It gives no e-mail address.
    pub fn x(id: impl Into<String>, secret: impl Into<String>) -> Self {
        let mut one = Self::custom(
            "x",
            "https://x.com/i/oauth2/authorize",
            "https://api.x.com/2/oauth2/token",
            "https://api.x.com/2/users/me?user.fields=profile_image_url",
            id,
            secret,
        );
        if let Kind::Asked { read, .. } = &mut one.kind {
            *read = Read::X;
        }
        one.basic = true;
        one.scopes(["users.read", "tweet.read"])
    }

    /// Microsoft. The tenant is `common` for everyone, `organizations` for work and school, or
    /// the id of yours.
    ///
    /// It does not say whether an e-mail address was checked, and whoever runs a tenant can write
    /// any address: find people by their `id`, and not by their e-mail.
    pub fn microsoft(id: impl Into<String>, secret: impl Into<String>, tenant: &str) -> Self {
        let issuer = format!("https://login.microsoftonline.com/{tenant}/v2.0");
        Self::open("microsoft", &issuer, id, secret)
    }

    /// Apple: the id of your service, your team, and the key that Apple let you download. Apple
    /// comes back with a form, so the route for it is a `post`. A name is only given the first
    /// time that someone comes.
    pub fn apple(id: impl Into<String>, team: &str, key_id: &str, pem: &str) -> Result<Self> {
        let mut one = Self::open("apple", "https://appleid.apple.com", id, "");
        let key = SigningKey::from_pem(pem)?;
        one.secret = ClientSecret::Apple { team: team.into(), key_id: key_id.into(), key };
        one.form = true;
        Ok(one.with("response_mode", "form_post").scopes(["name", "email", "openid"]))
    }

    /// Another name, when there are two of a kind.
    pub fn named(mut self, name: &str) -> Self {
        self.name = name.into();
        self
    }

    /// What to ask people for, instead of the usual.
    pub fn scopes<T: Into<String>>(mut self, scopes: impl IntoIterator<Item = T>) -> Self {
        self.scopes = scopes.into_iter().map(Into::into).collect();
        self
    }

    /// Something more for the address where people are sent: `("prompt", "select_account")`.
    pub fn with(mut self, name: &str, value: &str) -> Self {
        self.more.push((name.into(), value.into()));
        self
    }
}

impl std::fmt::Debug for Provider {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Provider({})", self.name)
    }
}
