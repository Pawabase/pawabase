//! The roles in an organization.
//!
//! Three kinds: built in, the project's (every organization has them), and an organization's own.
//! Nobody hands out more than they hold, and only owners make owners.

use deadpool_postgres::GenericClient;
use kernel::Result;
use serde_json::{Value, json};

use super::permissions::{AUDIT, SYSTEM};
use crate::{
    config::{OrgRole, Orgs},
    service::unprocessable,
};

/// The role that may do everything. It cannot be changed.
pub const OWNER: &str = "owner";

/// A role, and where it comes from.
#[derive(Clone, Debug)]
pub struct Role {
    pub key: String,
    pub name: String,
    pub description: String,
    pub permissions: Vec<String>,
    pub source: &'static str,
}

impl Role {
    /// As apps see it.
    pub fn view(&self) -> Value {
        json!({
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "permissions": self.permissions,
            "source": self.source,
            "editable": self.source == "organization",
        })
    }
}

/// The four roles there always are.
fn built_in() -> Vec<Role> {
    let role = |key: &str, name: &str, description: &str, permissions: Vec<String>| Role {
        key: key.into(),
        name: name.into(),
        description: description.into(),
        permissions,
        source: "built-in",
    };
    vec![
        role(
            OWNER,
            "Owner",
            "Everything, including deleting the organization and making other owners.",
            vec!["*".into()],
        ),
        role(
            "admin",
            "Admin",
            "Manages members, roles, teams and security.",
            SYSTEM
                .iter()
                .chain([&AUDIT])
                .map(|(k, _)| (*k).to_owned())
                .filter(|k| k != "org:delete")
                .collect(),
        ),
        role("member", "Member", "A regular member.", vec![]),
        role("viewer", "Viewer", "Can look but not change.", vec![]),
    ]
}

/// The roles every organization has. The project's settings may say what admin, member and viewer
/// allow.
pub fn project_roles(orgs: &Orgs) -> Vec<Role> {
    let mut roles = built_in();
    for OrgRole {
        key,
        name,
        description,
        permissions,
    } in &orgs.roles
    {
        let found = Role {
            key: key.clone(),
            name: name.clone(),
            description: description.clone(),
            permissions: permissions.clone(),
            source: "environment",
        };
        match roles.iter_mut().find(|r| r.key == *key) {
            Some(role) if role.key != OWNER => {
                *role = Role {
                    source: "built-in",
                    ..found
                }
            }
            Some(_) => {}
            None => roles.push(found),
        }
    }
    roles
}

/// Every role in one organization. One of its own that has the key of a project's role is left out.
pub async fn roles_of(client: &impl GenericClient, orgs: &Orgs, org: i64) -> Result<Vec<Role>> {
    let mut roles = project_roles(orgs);
    for r in client
        .query(
            "SELECT key, name, description, permissions \
                FROM auth.org_roles WHERE org_id = $1 \
                ORDER BY key",
            &[&org],
        )
        .await?
    {
        let role = Role {
            key: r.get(0),
            name: r.get(1),
            description: r.get(2),
            permissions: r.get(3),
            source: "organization",
        };
        if !roles.iter().any(|known| known.key == role.key) {
            roles.push(role);
        }
    }
    Ok(roles)
}

/// One role by its key, or a refusal that names it.
pub fn role<'a>(roles: &'a [Role], key: &str) -> Result<&'a Role> {
    roles.iter().find(|r| r.key == key).ok_or_else(|| {
        unprocessable(format!(
            "There is no role called \"{}\" here.",
            key.chars().take(63).collect::<String>()
        ))
    })
}

/// Checks the key of a role.
pub fn role_key(key: &str) -> Result<()> {
    if word(key) {
        Ok(())
    } else {
        Err(unprocessable(
            "A role's key is lowercase letters, digits, dashes and underscores.",
        ))
    }
}

/// Whether a key is made of small letters, digits, dashes and underscores.
pub fn word(key: &str) -> bool {
    key.len() <= 63
        && key.starts_with(|c: char| c.is_ascii_lowercase())
        && key
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
}
