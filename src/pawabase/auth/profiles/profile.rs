//! What an admin wrote down about a token for another service.

use serde::{Deserialize, Serialize};
use serde_json::Value;

/// What we put in ourselves.
const OURS: [&str; 12] =
    ["sub", "iss", "aud", "iat", "exp", "nbf", "jti", "sid", "env", "typ", "profile", "aal"];

/// Where a claim may come from. What people write about themselves is not among them, except
/// their name and picture.
const SOURCES: [&str; 14] = [
    "user.id",
    "user.email",
    "user.name",
    "user.email_verified",
    "user.avatar_url",
    "organization.id",
    "organization.slug",
    "organization.app_metadata",
    "membership.role",
    "membership.permissions",
    "membership.teams",
    "roles",
    "permissions",
    "session.aal",
];

/// Whether a claim is looked up or always the same.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    #[default]
    Source,
    Value,
}

/// One claim.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Claim {
    pub name: String,
    pub kind: Kind,
    pub source: String,
    pub value: Value,
    /// No token at all without it.
    pub required: bool,
    pub fallback: Value,
}

/// One kind of token.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct TokenProfile {
    pub name: String,
    pub description: String,
    /// Whom it is for. The service checks that it is itself.
    pub audience: String,
    /// How many seconds it works.
    pub ttl: i64,
    pub enabled: bool,
    pub require_org: bool,
    pub require_mfa: bool,
    pub claims: Vec<Claim>,
}

impl Default for TokenProfile {
    fn default() -> Self {
        Self {
            name: String::new(),
            description: String::new(),
            audience: String::new(),
            ttl: 300,
            enabled: true,
            require_org: false,
            require_mfa: false,
            claims: vec![],
        }
    }
}

fn is_source(source: &str) -> bool {
    SOURCES.contains(&source)
        || source.strip_prefix("user.app_metadata.").is_some_and(|path| {
            path.split('.').all(|part| {
                !part.is_empty() && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
            })
        })
}

impl TokenProfile {
    /// What is wrong with it, if anything.
    pub fn problem(&self) -> Option<String> {
        let name = &self.name;
        let wrong = |what: &str| Some(format!("\"{name}\": {what}"));
        if name.len() > 63
            || !name.starts_with(|c: char| c.is_ascii_lowercase())
            || !name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        {
            return wrong("a name is small letters, digits and dashes, and starts with a letter");
        }
        let audience = self.audience.trim();
        if audience.is_empty() || audience != self.audience || audience.len() > 255 {
            return wrong("the audience has 1 to 255 characters");
        }
        // a token for ourselves would sign someone in
        if audience.to_ascii_lowercase().starts_with("pawabase") {
            return wrong("the audience cannot start with \"pawabase\"");
        }
        if !(30..=3600).contains(&self.ttl) {
            return wrong("it lives 30 to 3600 seconds");
        }
        if self.description.chars().count() > 300 || self.claims.len() > 32 {
            return wrong(
                "the description has at most 300 characters, and there are at most 32 claims",
            );
        }
        for (at, claim) in self.claims.iter().enumerate() {
            let key = &claim.name;
            if key.len() > 64
                || !key.starts_with(|c: char| c.is_ascii_alphabetic())
                || !key.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
                || OURS.contains(&key.as_str())
                || self.claims[..at].iter().any(|c| c.name == *key)
            {
                return wrong(&format!("\"{key}\" cannot be the name of a claim here"));
            }
            if claim.kind == Kind::Source && !is_source(&claim.source) {
                return wrong(&format!("\"{key}\" comes from nowhere we know"));
            }
        }
        (serde_json::to_string(self).map_or(0, |s| s.len()) > 16 << 10)
            .then(|| format!("\"{name}\": it takes more than 16 KB"))
    }
}
