//! What someone may do.

use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// What someone may do: names such as `posts:write`, where `posts:*` is everything with posts and
/// `*` is everything. A `!` in front takes something away, whatever else is given.
///
/// ```
/// use ax1s_auth::Grants;
///
/// let editor = Grants::from(["posts:*", "!posts:delete"]);
/// assert!(editor.allow("posts:write"));
/// assert!(!editor.allow("posts:delete"));
/// assert!(!editor.allow("users:read"));
/// ```
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct Grants(BTreeSet<String>);

impl Grants {
    /// Nothing.
    pub fn new() -> Self {
        Self::default()
    }

    /// Whether this is allowed.
    pub fn allow(&self, what: &str) -> bool {
        let mut allowed = false;
        for grant in &self.0 {
            match grant.strip_prefix('!') {
                Some(not) if fits(not, what) => return false,
                Some(_) => {}
                None => allowed |= fits(grant, what),
            }
        }
        allowed
    }

    /// What both allow, such as a user and the API key that they made. A key that asks for more
    /// than its user has does not get it.
    pub fn both(&self, other: &Self, what: &str) -> bool {
        self.allow(what) && other.allow(what)
    }

    /// Adds some.
    pub fn add(&mut self, more: impl Into<Grants>) {
        self.0.extend(more.into().0);
    }

    /// Whether there are none.
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// Each as it was written.
    pub fn iter(&self) -> impl Iterator<Item = &str> {
        self.0.iter().map(String::as_str)
    }
}

/// `posts:*` fits `posts:write` and `posts:comments:write`, and not `posts`.
fn fits(grant: &str, what: &str) -> bool {
    match grant.strip_suffix('*') {
        Some("") => true,
        Some(start) if start.ends_with(':') => what.len() > start.len() && what.starts_with(start),
        _ => grant == what,
    }
}

impl<T: Into<String>, I: IntoIterator<Item = T>> From<I> for Grants {
    fn from(names: I) -> Self {
        Self(names.into_iter().map(Into::into).collect())
    }
}

/// Names for what people may do together.
///
/// ```
/// use ax1s_auth::Roles;
///
/// let roles = Roles::new()
///     .role("reader", ["posts:read"])
///     .role("editor", ["@reader", "posts:write"]) // what a reader may, and more
///     .role("admin", ["*"]);
///
/// let may = roles.grants(["editor"]);
/// assert!(may.allow("posts:read") && may.allow("posts:write") && !may.allow("users:read"));
/// ```
#[derive(Debug, Clone, Default)]
pub struct Roles(BTreeMap<String, Grants>);

impl Roles {
    /// None yet.
    pub fn new() -> Self {
        Self::default()
    }

    /// Adds a role. `@other` in it means all that this other role may.
    ///
    /// # Panics
    /// When there is no such other role yet: a misspelled one should not go unseen.
    #[track_caller]
    pub fn role(mut self, name: &str, may: impl Into<Grants>) -> Self {
        let mut grants = Grants::new();
        for grant in may.into().0 {
            match grant.strip_prefix('@') {
                Some(other) => {
                    let other = self.0.get(other);
                    let other = other.unwrap_or_else(|| {
                        panic!("The role {name:?} builds on {grant:?}. Add that one before it.")
                    });
                    grants.0.extend(other.0.iter().cloned());
                }
                None => {
                    grants.0.insert(grant);
                }
            }
        }
        self.0.insert(name.into(), grants);
        self
    }

    /// What someone with these roles may do. A role that is not here gives nothing.
    pub fn grants<T: AsRef<str>>(&self, roles: impl IntoIterator<Item = T>) -> Grants {
        let mut all = Grants::new();
        for role in roles {
            match self.0.get(role.as_ref()) {
                Some(grants) => all.0.extend(grants.0.iter().cloned()),
                None => tracing::warn!("there is no role {:?}", role.as_ref()),
            }
        }
        all
    }
}
