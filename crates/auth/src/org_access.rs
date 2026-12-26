//! What a member may do in an organization.
//!
//! A role allows permissions: some about the organization itself (`org:…`), the rest the app's own, named in the project's settings. Three kinds of role:
//! built in, the project's (every organization has them), and an organization's own. Nobody hands out more than they hold, and only owners make owners.

use std::collections::BTreeSet;
use deadpool_postgres::GenericClient;
use kernel::{Error, Org, Result};
use serde_json::{Value, json};
use tokio_postgres::Row;
use chrono::{DateTime, Utc};
use crate::{config::{OrgPermission, OrgRole, Orgs}, service::unprocessable};

pub const OWNER: &str = "owner";
pub const SYSTEM: [(&str, &str); 7] = [
    ("org:update", "Rename the organization and change its details"), ("org:delete", "Delete the organization"), ("org:members.invite", "Invite people and take invitations back"),
    ("org:members.manage", "Change members' roles and remove members"), ("org:roles.manage", "Make and change the organization's own roles"),
    ("org:teams.manage", "Make teams and choose who is in them"), ("org:security.manage", "Change how members must sign in"),
];
/// Reading what happened is its own permission, listed after the ones that change something.
pub const AUDIT: (&str, &str) = ("org:audit.read", "Read what happened in the organization");

#[derive(Clone, Debug)]
pub struct Role { pub key: String, pub name: String, pub description: String, pub permissions: Vec<String>, pub source: &'static str }
impl Role {
    pub fn view(&self) -> Value { json!({"key": self.key, "name": self.name, "description": self.description, "permissions": self.permissions, "source": self.source, "editable": self.source == "organization"}) }
}
fn built_in() -> Vec<Role> {
    let role = |key: &str, name: &str, description: &str, permissions: Vec<String>| Role { key: key.into(), name: name.into(), description: description.into(), permissions, source: "built-in" };
    vec![
        role(OWNER, "Owner", "Everything, including deleting the organization and making other owners.", vec!["*".into()]),
        role("admin", "Admin", "Manages members, roles, teams and security.", SYSTEM.iter().chain([&AUDIT]).map(|(k, _)| (*k).to_owned()).filter(|k| k != "org:delete").collect()),
        role("member", "Member", "A regular member.", vec![]),
        role("viewer", "Viewer", "Can look but not change.", vec![]),
    ]
}
/// The roles every organization has. The project's settings may say what admin, member and viewer allow.
pub fn project_roles(orgs: &Orgs) -> Vec<Role> {
    let mut roles = built_in();
    for OrgRole { key, name, description, permissions } in &orgs.roles {
        let found = Role { key: key.clone(), name: name.clone(), description: description.clone(), permissions: permissions.clone(), source: "environment" };
        match roles.iter_mut().find(|r| r.key == *key) { Some(role) if role.key != OWNER => *role = Role { source: "built-in", ..found }, Some(_) => {} None => roles.push(found) }
    }
    roles
}
pub async fn roles_of(client: &impl GenericClient, orgs: &Orgs, org: i64) -> Result<Vec<Role>> {
    let mut roles = project_roles(orgs);
    for r in client.query("SELECT key, name, description, permissions FROM auth.org_roles WHERE org_id = $1 ORDER BY key", &[&org]).await? {
        let role = Role { key: r.get(0), name: r.get(1), description: r.get(2), permissions: r.get(3), source: "organization" };
        if !roles.iter().any(|known| known.key == role.key) { roles.push(role); }
    }
    Ok(roles)
}
pub fn catalog(orgs: &Orgs) -> Vec<(String, String)> {
    SYSTEM.iter().chain([&AUDIT]).map(|(k, d)| ((*k).to_owned(), (*d).to_owned())).chain(orgs.permissions.iter().map(|p| (p.key.clone(), p.description.clone()))).collect()
}
/// What permissions stand for now: `invoices.*` is every one that starts so, and ones the project no longer has are left out.
pub fn expand(orgs: &Orgs, granted: &[String]) -> BTreeSet<String> {
    let known = catalog(orgs);
    let mut all = BTreeSet::new();
    for one in granted {
        if one == "*" { all.insert(one.clone()); }
        else if let Some(start) = one.strip_suffix('*').filter(|s| s.ends_with(['.', ':'])) { all.extend(known.iter().filter(|(k, _)| k.starts_with(start)).map(|(k, _)| k.clone())); }
        else if known.iter().any(|(k, _)| k == one) { all.insert(one.clone()); }
    }
    all
}
fn word(key: &str) -> bool { key.len() <= 63 && key.starts_with(|c: char| c.is_ascii_lowercase()) && key.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b)) }
pub fn role_key(key: &str) -> Result<()> { if word(key) { Ok(()) } else { Err(unprocessable("A role's key is lowercase letters, digits, dashes and underscores.")) } }
pub fn check_permissions(orgs: &Orgs, permissions: &[String]) -> Result<Vec<String>> {
    if permissions.len() > 200 { return Err(unprocessable("A role has at most 200 permissions.")); }
    let known = catalog(orgs);
    for one in permissions {
        let there = match one.strip_suffix('*') { Some(start) => start.ends_with(['.', ':']) && known.iter().any(|(k, _)| k.starts_with(start)), None => known.iter().any(|(k, _)| k == one) };
        if !there { return Err(unprocessable(format!("\"{one}\" is not one of this project's permissions."))); }
    }
    Ok(permissions.iter().cloned().collect::<BTreeSet<_>>().into_iter().collect())
}
/// What the project's settings say about organizations.
pub fn check_settings(orgs: &Orgs) -> Result<()> {
    if orgs.roles.len() > 50 || orgs.permissions.len() > 500 { return Err(unprocessable("orgs: at most 50 roles and 500 permissions.")); }
    for OrgPermission { key, .. } in &orgs.permissions { if key.starts_with("org:") || !key.split('.').all(word) { return Err(unprocessable(format!("orgs.permissions: \"{key}\" is not a permission's name, like invoices.write."))); } }
    for role in &orgs.roles {
        role_key(&role.key)?;
        if role.key == OWNER { return Err(unprocessable("orgs.roles: an owner may do everything; that cannot change.")); }
        check_permissions(orgs, &role.permissions)?;
    }
    Ok(())
}

#[derive(Clone, Debug)]
pub struct Details { pub id: i64, pub slug: String, pub name: String, pub metadata: Value, pub app_metadata: Value, pub require_mfa: bool, pub max_members: Option<i32>, pub suspended_at: Option<DateTime<Utc>>, pub created_at: DateTime<Utc> }
pub const COLUMNS: &str = "o.id, o.slug, o.name, o.metadata, o.app_metadata, o.require_mfa, o.max_members, o.suspended_at, o.created_at";
impl Details {
    pub fn read(r: &Row) -> Self { Self { id: r.get(0), slug: r.get(1), name: r.get(2), metadata: r.get(3), app_metadata: r.get(4), require_mfa: r.get(5), max_members: r.get(6), suspended_at: r.get(7), created_at: r.get(8) } }
    pub fn view(&self) -> Value {
        json!({"id": self.id, "slug": self.slug, "name": self.name, "metadata": self.metadata, "app_metadata": self.app_metadata, "require_mfa": self.require_mfa, "max_members": self.max_members, "suspended": self.suspended_at.is_some(), "created_at": self.created_at})
    }
}
/// One member's place in one organization.
#[derive(Clone, Debug)]
pub struct Access { pub org: Details, pub role: String, pub permissions: BTreeSet<String>, pub teams: Vec<String> }
/// How an organization is named: by an app, or by a session.
pub enum Which<'a> { Slug(&'a str), Id(i64) }

impl Access {
    pub async fn find(client: &impl GenericClient, orgs: &Orgs, which: Which<'_>, user: &str) -> Result<Option<Self>> {
        let sql = |by: &str| format!("SELECT {COLUMNS}, m.role, ARRAY(SELECT team FROM auth.org_team_members t WHERE t.org_id = o.id AND t.user_id = m.user_id ORDER BY 1),
            ARRAY(SELECT DISTINCT t.role FROM auth.org_team_members tm JOIN auth.org_teams t ON t.org_id = tm.org_id AND t.slug = tm.team WHERE tm.org_id = o.id AND tm.user_id = m.user_id AND t.role IS NOT NULL)
            FROM auth.orgs o JOIN auth.org_members m ON m.org_id = o.id WHERE {by} AND m.user_id = $2");
        let row = match which {
            Which::Slug(slug) => client.query_opt(&client.prepare_cached(&sql("o.slug = $1")).await?, &[&slug, &user]).await?,
            Which::Id(id) => client.query_opt(&client.prepare_cached(&sql("o.id = $1")).await?, &[&id, &user]).await?,
        };
        let Some(row) = row else { return Ok(None) };
        let (org, role, teams, from_teams): (_, String, _, Vec<String>) = (Details::read(&row), row.get(9), row.get(10), row.get(11));
        let roles = roles_of(client, orgs, org.id).await?;
        let mut permissions = BTreeSet::new();
        for role_held in roles.iter().filter(|r| r.key == role || r.key != OWNER && from_teams.contains(&r.key)) { permissions.extend(expand(orgs, &role_held.permissions)); }
        if permissions.contains("*") { permissions = BTreeSet::from(["*".into()]); }
        Ok(Some(Self { org, role, permissions, teams }))
    }
    pub fn is_owner(&self) -> bool { self.role == OWNER }
    pub fn can(&self, permission: &str) -> bool { self.permissions.contains("*") || self.permissions.contains(permission) }
    pub fn covers(&self, wanted: &BTreeSet<String>) -> bool { self.permissions.contains("*") || !wanted.contains("*") && wanted.is_subset(&self.permissions) }
    /// Whether a session with this assurance may work in it now.
    pub fn usable(&self, aal: &str) -> Result<()> {
        if self.org.suspended_at.is_some() { return Err(Error::conflict("This organization is suspended.").code("org_suspended")); }
        if self.org.require_mfa && aal != "aal2" { return Err(Error::conflict("This organization asks for a second step when signing in.").code("org_mfa_required")); }
        Ok(())
    }
    pub fn claims(&self) -> Org { Org { id: self.org.id.to_string(), slug: self.org.slug.clone(), role: self.role.clone(), permissions: self.permissions.iter().cloned().collect(), teams: self.teams.clone() } }
    pub fn view(&self) -> Value {
        let mut view = self.org.view();
        view["role"] = json!(self.role);
        view["permissions"] = json!(self.permissions);
        view["my_teams"] = json!(self.teams);
        view
    }
    /// Refuses giving someone a role that allows more than the giver may do.
    pub fn may_give(&self, orgs: &Orgs, role: &Role) -> Result<()> {
        if role.key == OWNER && !self.is_owner() { return Err(Error::forbidden("Only an owner can make someone an owner.")); }
        if !self.covers(&expand(orgs, &role.permissions)) { return Err(Error::forbidden("That role allows more than you may do yourself.")); }
        Ok(())
    }
}
pub fn role<'a>(roles: &'a [Role], key: &str) -> Result<&'a Role> { roles.iter().find(|r| r.key == key).ok_or_else(|| unprocessable(format!("There is no role called \"{}\" here.", key.chars().take(63).collect::<String>()))) }
