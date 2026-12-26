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
    #[serde(default)] pub roles: Vec<String>,
    #[serde(default)] pub permissions: Vec<String>,
    #[serde(default)] pub org: Option<Org>,
    /// `aal1`: one proof, `aal2`: two.
    #[serde(default)] pub aal: String,
    #[serde(default)] pub session: String,
    /// Facts a project's own code added when the token was made.
    #[serde(default)] pub claims: Map<String, Value>,
}
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
pub struct Org { pub id: String, pub slug: String, pub role: String, #[serde(default)] pub permissions: Vec<String>, #[serde(default)] pub teams: Vec<String> }

/// The key a request came with.
#[derive(Clone, Debug, Default, PartialEq)]
pub enum Credential {
    /// None: only addresses that are open to anyone.
    #[default] None,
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
    pub fn is_service(&self) -> bool { matches!(self, Self::Secret { .. } | Self::Studio { .. }) }
    pub fn actor(&self) -> Option<&str> { match self { Self::Studio { email, .. } => Some(email), Self::Secret { id } => Some(id), Self::Function { name } => Some(name), _ => None } }
}

/// What policies see: `$auth`, `$credential`, `$request`.
pub fn policy_context(caller: Option<&Caller>, credential: &Credential, request: Value, settings: &Value) -> Value {
    let auth = match caller {
        None => json!({"authenticated": false, "kind": "anonymous", "roles": [], "permissions": [], "org_permissions": [], "org_teams": []}),
        Some(c) => {
            let org = c.org.as_ref();
            json!({
                "authenticated": true, "kind": c.kind, "user_id": c.id, "email": c.email, "roles": c.roles, "permissions": c.permissions, "aal": c.aal,
                "session_id": c.session, "claims": c.claims,
                "org": org.map(|o| &o.slug), "org_id": org.map(|o| &o.id), "org_role": org.map(|o| &o.role),
                "org_permissions": org.map(|o| o.permissions.clone()).unwrap_or_default(), "org_teams": org.map(|o| o.teams.clone()).unwrap_or_default(),
            })
        }
    };
    json!({"auth": auth, "credential": {"is_service": credential.is_service() && caller.is_none()}, "request": request, "settings": settings, "now": chrono::Utc::now().to_rfc3339()})
}
