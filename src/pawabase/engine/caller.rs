//! Who is asking. A person, a machine, an app's key: one idea, and what policies see as `$auth`.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

/// Someone signed in, as their token says. The claims were checked; nothing is looked up.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
pub struct Caller {
    /// `user` or `machine`.
    pub kind: String,
    pub id: String,
    pub email: Option<String>,
    #[serde(default)]
    pub roles: Vec<String>,
    #[serde(default)]
    pub permissions: Vec<String>,
    /// The organization they are working in now, if any.
    #[serde(default)]
    pub org: Option<Org>,
    /// How sure we are that it is them: `aal1` is one proof, `aal2` two.
    #[serde(default)]
    pub aal: String,
    #[serde(default)]
    pub session: String,
    /// Facts a project's own code added when the token was made.
    #[serde(default)]
    pub claims: Map<String, Value>,
    /// What they say about themselves. Never decide by it what someone may do.
    #[serde(default)]
    pub profile: Map<String, Value>,
}

/// An organization of the project's users, and what the caller is in it.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
pub struct Org {
    pub id: String,
    pub slug: String,
    pub role: String,
    #[serde(default)]
    pub permissions: Vec<String>,
    #[serde(default)]
    pub teams: Vec<String>,
}

/// The key a request came with.
#[derive(Clone, Debug, Default, PartialEq)]
pub enum Credential {
    /// None: only addresses that are open to anyone.
    #[default]
    None,
    /// In browsers and apps: policies apply.
    Publishable { id: String },
    /// On servers: past every policy.
    Secret { id: String },
    /// Someone in Studio: as a secret key.
    Studio { id: String, email: String },
    /// A running function, as whoever called it.
    Function { name: String },
}

impl Credential {
    /// Whether it goes past policies when nobody is signed in beside it.
    pub fn is_service(&self) -> bool {
        matches!(self, Self::Secret { .. } | Self::Studio { .. })
    }

    /// Whom a log names. A publishable key names nobody: everyone has the same one.
    pub fn actor(&self) -> Option<&str> {
        match self {
            Self::Studio { email, .. } => Some(email),
            Self::Secret { id } => Some(id),
            Self::Function { name } => Some(name),
            _ => None,
        }
    }
}

/// What policies see: `$auth`, `$credential`, `$request`, `$settings` and `$now`.
///
/// For someone who is not signed in there is no `user_id` at all. What is missing never matches in
/// a policy, so nobody owns a record without an owner.
pub fn policy_context(
    caller: Option<&Caller>,
    credential: &Credential,
    request: Value,
    settings: &Value,
) -> Value {
    let auth = match caller {
        None => json!({
            "authenticated": false,
            "kind": "anonymous",
            "roles": [],
            "permissions": [],
            "org_permissions": [],
            "org_teams": [],
        }),
        Some(caller) => {
            let org = caller.org.as_ref();
            json!({
                "authenticated": true,
                "kind": caller.kind,
                "user_id": caller.id,
                "email": caller.email,
                "roles": caller.roles,
                "permissions": caller.permissions,
                "aal": caller.aal,
                "session_id": caller.session,
                "claims": caller.claims,
                "profile": caller.profile,
                "org": org.map(|org| &org.slug),
                "org_id": org.map(|org| &org.id),
                "org_role": org.map(|org| &org.role),
                "org_permissions": org.map(|org| org.permissions.clone()).unwrap_or_default(),
                "org_teams": org.map(|org| org.teams.clone()).unwrap_or_default(),
            })
        }
    };
    json!({
        "auth": auth,
        "credential": {"is_service": credential.is_service() && caller.is_none()},
        "request": request,
        "settings": settings,
        // One moment for the whole request: every condition about time sees the same.
        "now": chrono::Utc::now().to_rfc3339(),
    })
}
