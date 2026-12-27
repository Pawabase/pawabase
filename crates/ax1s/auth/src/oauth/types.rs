//! What goes back and forth.

use crate::{Profile, Secret};
use serde::{Deserialize, Serialize};

/// Where to send someone.
#[derive(Debug, Clone)]
pub struct Away {
    /// The address at the other service.
    pub url: String,
    /// To keep in a cookie of their browser, and to give to [`OAuth::finish`].
    pub state: Secret,
    /// They come back with a form from another site. Only a cookie with `SameSite=None` is sent
    /// then.
    pub form: bool,
}

/// What someone comes back with, after the `?` or in a form.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct Back {
    /// To exchange.
    pub code: Option<String>,
    /// Which question it answers.
    pub state: Option<String>,
    /// What went wrong, such as `access_denied`.
    pub error: Option<String>,
    /// Who answers, when they say it.
    pub iss: Option<String>,
    /// Apple gives a name here, once.
    pub user: Option<String>,
}

/// Someone who came back.
#[derive(Debug, Clone)]
pub struct Came {
    /// Who they are.
    pub profile: Profile,
    /// For asking the service more in their name.
    pub tokens: ProviderTokens,
    /// Where they wanted to go.
    pub next: String,
    /// The user who was signed in and adds this service, if [`OAuth::link`] was used.
    pub link: Option<String>,
}

/// What the service gave for asking it more.
#[derive(Clone, Deserialize, Serialize)]
pub struct ProviderTokens {
    /// For asking.
    pub access_token: String,
    /// For another when that is over.
    #[serde(default)]
    pub refresh_token: Option<String>,
    /// How many seconds it lasts.
    #[serde(default)]
    pub expires_in: Option<u64>,
    /// What it is for.
    #[serde(default)]
    pub scope: Option<String>,
    #[serde(default, skip_serializing)]
    pub(super) id_token: Option<String>,
}

impl std::fmt::Debug for ProviderTokens {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "ProviderTokens({:?})", self.scope)
    }
}
