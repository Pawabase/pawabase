//! A connection: the provider's details, who becomes what, and whether it is the only way in.

use ax1s_db::{Executor, Record, Sql, sql};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::auth::{
    oauth::{KNOWN, callback},
    orgs::{OWNER, Role, role},
    service::{Svc, unprocessable},
};
use crate::engine::{Error, Result, net};

const COLUMNS: &str = "s.name, s.org_id, s.issuer, s.client_id, s.sealed, s.scopes, s.brand, \
    s.enabled, s.required, s.trust_email, s.default_role, s.groups_attribute, s.role_mapping, \
    s.created_at, o.slug, o.name, ARRAY(SELECT domain FROM auth.org_domains d \
    WHERE d.org_id = o.id AND d.verified_at IS NOT NULL ORDER BY 1)";
/// What stands for a secret that is there.
const HELD: &str = "••••••••";

/// One organization's own sign-in.
#[derive(Clone, Default)]
pub struct Connection {
    pub name: String,
    pub org: i64,
    pub issuer: String,
    pub client_id: String,
    sealed: Option<Vec<u8>>,
    pub scopes: String,
    brand: String,
    pub enabled: bool,
    required: bool,
    pub trust_email: bool,
    pub default_role: String,
    pub groups_attribute: String,
    /// A group there, and the role it gives here. The first that fits counts.
    pub role_mapping: Map<String, Value>,
    created_at: DateTime<Utc>,
    org_slug: String,
    org_name: String,
    domains: Vec<String>,
}

/// What an admin says about one.
#[derive(Deserialize)]
pub struct Said {
    pub name: Option<String>,
    #[serde(rename = "type")]
    pub kind: Option<String>,
    pub organization: Option<String>,
    settings: Option<Map<String, Value>>,
    enabled: Option<bool>,
    required: Option<bool>,
    trust_email: Option<bool>,
    default_role: Option<String>,
    groups_attribute: Option<String>,
    role_mapping: Option<Map<String, Value>>,
}

impl Connection {
    pub fn new(name: &str, org: i64) -> Result<Self> {
        let good = (2..=63).contains(&name.len())
            && !name.starts_with('-')
            && !name.ends_with('-')
            && name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-');
        if !good || KNOWN.contains(&name) {
            return Err(unprocessable(
                "A connection's name is 2 to 63 lowercase letters, digits and dashes, and not the \
                    name of a provider like google.",
            ));
        }
        Ok(Self {
            name: name.into(),
            org,
            trust_email: true,
            default_role: "member".into(),
            ..Default::default()
        })
    }

    fn read(row: &Record) -> Self {
        Self {
            name: row.get(0),
            org: row.get(1),
            issuer: row.get(2),
            client_id: row.get(3),
            sealed: row.get(4),
            scopes: row.get(5),
            brand: row.get(6),
            enabled: row.get(7),
            required: row.get(8),
            trust_email: row.get(9),
            default_role: row.get(10),
            groups_attribute: row.get(11),
            role_mapping: row.get::<_, Value>(12).as_object().cloned().unwrap_or_default(),
            created_at: row.get(13),
            org_slug: row.get(14),
            org_name: row.get(15),
            domains: row.get(16),
        }
    }

    pub async fn all(db: &dyn Executor) -> Result<Vec<Self>> {
        let sql = format!(
            "SELECT {COLUMNS} FROM auth.sso s JOIN auth.orgs o ON o.id = s.org_id \
                ORDER BY s.name LIMIT 1000"
        );
        Ok(db.all::<Record>(Sql::raw(sql)).await?.iter().map(Self::read).collect())
    }

    pub async fn find(db: &dyn Executor, name: &str) -> Result<Option<Self>> {
        let sql = format!(
            "SELECT {COLUMNS} FROM auth.sso s JOIN auth.orgs o ON o.id = s.org_id \
                WHERE s.name = $1"
        );
        Ok(db.maybe::<Record>(Sql::numbered(sql, &[&name])).await?.as_ref().map(Self::read))
    }

    /// Whether everything a sign-in needs is there.
    pub fn complete(&self) -> bool {
        !self.issuer.is_empty() && !self.client_id.is_empty() && self.sealed.is_some()
    }

    pub fn secret(&self, svc: &Svc) -> Result<String> {
        let sealed = self.sealed.as_deref().unwrap_or_default();
        String::from_utf8(svc.app.seal.open(&self.purpose(), sealed)?).map_err(Error::internal)
    }

    fn purpose(&self) -> String {
        format!("sso {}", self.name)
    }

    /// Lays what an admin said over it, and checks the whole. Nothing is kept yet.
    pub fn apply(&mut self, svc: &Svc, said: Said, roles: &[Role]) -> Result<()> {
        if said.kind.is_some_and(|kind| kind != "oidc") {
            return Err(unprocessable(
                "This server speaks OpenID Connect. Okta, Microsoft Entra, Google Workspace and \
                    Keycloak all do too: make an OpenID Connect app there instead of a SAML one.",
            )
            .code("saml_not_supported"));
        }
        for (name, value) in said.settings.unwrap_or_default() {
            let text = match value {
                Value::Null => String::new(),
                Value::String(text) if text.len() <= 2000 => text.trim().to_owned(),
                _ => return Err(unprocessable(format!("settings.{name} is a text."))),
            };
            match name.as_str() {
                "issuer" => self.issuer = text.trim_end_matches('/').into(),
                "client_id" => self.client_id = text,
                "client_secret" if text == HELD => {}
                "client_secret" => {
                    self.sealed = (!text.is_empty())
                        .then(|| svc.app.seal.seal(&self.purpose(), text.as_bytes()));
                }
                "scopes" => self.scopes = text,
                "provider_brand" => self.brand = text,
                _ => {
                    return Err(unprocessable(format!(
                        "settings.{name} is not one of issuer, client_id, client_secret, scopes."
                    )));
                }
            }
        }
        if !self.issuer.is_empty() {
            net::check(&self.issuer, svc.app.settings.functions.private_network)?;
        }
        if let Some(enabled) = said.enabled {
            self.enabled = enabled;
            // off, it cannot be the only way in
            self.required &= enabled;
        }
        self.required = said.required.unwrap_or(self.required);
        self.trust_email = said.trust_email.unwrap_or(self.trust_email);
        if let Some(attribute) = said.groups_attribute {
            self.groups_attribute = attribute.trim().chars().take(255).collect();
        }
        if let Some(role) = said.default_role {
            self.default_role = role;
        }
        if let Some(mapping) = said.role_mapping {
            if mapping.len() > 200 {
                return Err(unprocessable("role_mapping: at most 200 groups."));
            }
            self.role_mapping = mapping;
        }
        let given = self.role_mapping.values().map(|role| role.as_str().unwrap_or_default());
        for key in given.chain([self.default_role.as_str()]) {
            role(roles, key)?;
            if key == OWNER {
                return Err(unprocessable("An organization's sign-in cannot make owners."));
            }
        }
        if self.enabled && !self.complete() {
            return Err(unprocessable(
                "Add the issuer, the client id and the client secret before turning it on.",
            ));
        }
        if self.required && !self.enabled {
            return Err(unprocessable("Turn it on before requiring it."));
        }
        Ok(())
    }

    /// Keeps a new one, or what changed about one.
    ///
    /// Someone else's "person 42" is another person: with another issuer, who was known through it
    /// is forgotten, and found again by their address.
    pub async fn save(&self, db: &dyn Executor, before: Option<&Self>) -> Result<()> {
        let mapping = Value::Object(self.role_mapping.clone());
        let done = if before.is_some() {
            db.run(sql!(
                "UPDATE auth.sso SET issuer = {self.issuer}, client_id = {self.client_id}, \
                    sealed = {self.sealed}, scopes = {self.scopes}, brand = {self.brand}, \
                    enabled = {self.enabled}, required = {self.required}, \
                    trust_email = {self.trust_email}, default_role = {self.default_role}, \
                    groups_attribute = {self.groups_attribute}, role_mapping = {mapping} \
                    WHERE name = {self.name}"
            ))
            .await?
        } else {
            db.run(sql!(
                "INSERT INTO auth.sso (name, org_id, issuer, client_id, sealed, scopes, brand, \
                    enabled, required, trust_email, default_role, groups_attribute, role_mapping) \
                    SELECT {self.name}, {self.org}, {self.issuer}, {self.client_id}, \
                    {self.sealed}, {self.scopes}, {self.brand}, {self.enabled}, {self.required}, \
                    {self.trust_email}, {self.default_role}, {self.groups_attribute}, {mapping} \
                    WHERE NOT EXISTS (SELECT 1 FROM auth.providers WHERE name = {self.name}) \
                    ON CONFLICT DO NOTHING"
            ))
            .await?
        };
        if done == 0 {
            return Err(Error::conflict(
                "That name is taken, or this organization has a connection already.",
            )
            .code("already_exists"));
        }
        if before.is_none_or(|before| before.issuer != self.issuer) {
            self.forget_people(db).await?;
        }
        Ok(())
    }

    pub async fn remove(&self, db: &dyn Executor) -> Result<()> {
        db.run(sql!("DELETE FROM auth.sso WHERE name = {self.name}")).await?;
        self.forget_people(db).await
    }

    async fn forget_people(&self, db: &dyn Executor) -> Result<()> {
        db.run(sql!("DELETE FROM auth.identities WHERE provider = {self.name}")).await?;
        Ok(())
    }

    /// As an admin sees it. The secret is never shown.
    pub fn view(&self, svc: &Svc) -> Value {
        let state = match () {
            () if !self.complete() => "needs_setup",
            () if self.domains.is_empty() => "needs_domain",
            () if self.enabled => "active",
            () => "disabled",
        };
        json!({
            "name": self.name,
            "type": "oidc",
            "organization": {"slug": self.org_slug, "name": self.org_name},
            "settings": {
                "issuer": self.issuer,
                "client_id": self.client_id,
                "client_secret": if self.sealed.is_some() { HELD } else { "" },
                "scopes": self.scopes,
                "provider_brand": self.brand,
            },
            "enabled": self.enabled,
            "required": self.required,
            "trust_email": self.trust_email,
            "default_role": self.default_role,
            "groups_attribute": self.groups_attribute,
            "role_mapping": self.role_mapping,
            "domains": self.domains,
            "state": state,
            "addresses": {"redirect_uri": callback(svc, &self.name)},
            "created_at": self.created_at,
        })
    }

    /// The role the groups someone is in there give them here.
    pub fn role_for(&self, claims: &Value) -> Option<&str> {
        let name = self.groups_attribute.as_str();
        // Keycloak keeps them one deeper: `realm_access.roles`
        let found = match claims.get(name) {
            Some(found) => found,
            None => name.split('.').try_fold(claims, |at, part| at.get(part))?,
        };
        let groups: Vec<String> = match found {
            Value::Array(all) => {
                all.iter().filter_map(Value::as_str).map(str::to_lowercase).collect()
            }
            Value::String(one) => vec![one.to_lowercase()],
            _ => return None,
        };
        self.role_mapping
            .iter()
            .find(|(group, _)| groups.contains(&group.to_lowercase()))
            .and_then(|(_, role)| role.as_str())
    }
}
