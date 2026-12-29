//! Machines: services and AI agents that call the project as themselves.

use ax1s_db::{Executor, Record, Sql, sql};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use super::scopes::{narrow, permissions};
use crate::auth::{
    config::Orgs,
    orgs::{Details, details, member_permissions},
    service::{title, unprocessable},
    users::{self, roles_exist},
};
use crate::engine::{Caller, Error, Org, Result};

/// How the session of a machine starts, in place of a real one.
pub const MACHINE_SESSION: &str = "machine:";

/// A machine, with its organization's short name.
pub struct Machine {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub description: String,
    pub roles: Vec<String>,
    pub permissions: Vec<String>,
    pub org_id: Option<i64>,
    pub org: Option<String>,
    pub app_metadata: Value,
    pub created_by: Option<String>,
    pub disabled_at: Option<DateTime<Utc>>,
    pub created_at: DateTime<Utc>,
    pub keys: i64,
}

const SELECT: &str = "SELECT m.id, m.name, m.kind, m.description, m.roles, m.permissions, \
    m.org_id, o.slug, m.app_metadata, m.created_by, m.disabled_at, m.created_at, \
    (SELECT count(*) FROM auth.keys k WHERE k.machine_id = m.id AND k.revoked_at IS NULL) \
    FROM auth.machines m LEFT JOIN auth.orgs o ON o.id = m.org_id";

fn read(row: &Record) -> Machine {
    Machine {
        id: row.get(0),
        name: row.get(1),
        kind: row.get(2),
        description: row.get(3),
        roles: row.get(4),
        permissions: row.get(5),
        org_id: row.get(6),
        org: row.get(7),
        app_metadata: row.get(8),
        created_by: row.get(9),
        disabled_at: row.get(10),
        created_at: row.get(11),
        keys: row.get(12),
    }
}

/// One by its id, or a 404.
pub async fn machine(db: &dyn Executor, id: &str) -> Result<Machine> {
    db.maybe::<Record>(Sql::numbered(format!("{SELECT} WHERE m.id = $1"), &[&id]))
        .await?
        .as_ref()
        .map(read)
        .ok_or_else(|| Error::not_found("There is no such machine."))
}

/// All of them, newest first.
pub async fn machines(db: &dyn Executor) -> Result<Vec<Machine>> {
    let rows = db
        .all::<Record>(Sql::raw(format!("{SELECT} ORDER BY m.created_at DESC, m.id LIMIT 1000")))
        .await?;
    Ok(rows.iter().map(read).collect())
}

impl Machine {
    pub fn view(&self) -> Value {
        json!({
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "roles": self.roles,
            "permissions": self.permissions,
            "org": self.org,
            "app_metadata": self.app_metadata,
            "status": if self.disabled_at.is_some() { "disabled" } else { "active" },
            "created_by": self.created_by,
            "created_at": self.created_at,
            "keys": self.keys,
        })
    }

    /// Who it is in a request made with the key `key`, which may be limited to `scopes`.
    ///
    /// In its organization it may do what a member may. A limited key has no roles: a policy that
    /// asks for one would look past the limits.
    pub async fn caller(
        &self,
        db: &dyn Executor,
        orgs: &Orgs,
        key: &str,
        scopes: &[String],
    ) -> Result<Caller> {
        let mut held: Vec<String> = db
            .values(sql!(
                "SELECT DISTINCT p FROM auth.roles r, unnest(r.permissions) p \
                    WHERE r.key = ANY({self.roles})"
            ))
            .await?;
        held.extend(self.permissions.iter().cloned());
        held.sort();
        held.dedup();
        let org = match self.org_id {
            None => None,
            Some(id) => {
                let org: Details = details(db, id).await?;
                if org.suspended_at.is_some() {
                    return Err(
                        Error::conflict("This organization is suspended.").code("org_suspended")
                    );
                }
                let allowed = member_permissions(db, orgs, id).await?;
                Some(Org {
                    id: org.id.to_string(),
                    slug: org.slug,
                    role: if scopes.is_empty() { "member".into() } else { String::new() },
                    permissions: narrow(&allowed, scopes),
                    teams: vec![],
                })
            }
        };
        Ok(Caller {
            kind: "machine".into(),
            id: self.id.clone(),
            email: None,
            roles: if scopes.is_empty() { self.roles.clone() } else { vec![] },
            permissions: narrow(&held, scopes),
            org,
            aal: "aal1".into(),
            session: format!("{MACHINE_SESSION}{key}"),
            claims: Map::from_iter([(
                "machine".into(),
                json!({"name": self.name, "kind": self.kind}),
            )]),
            profile: Map::new(),
        })
    }
}

/// What an admin writes about a machine. Fields left out stay as they are.
#[derive(Deserialize)]
pub struct Change {
    pub name: Option<String>,
    pub kind: Option<String>,
    pub description: Option<String>,
    pub roles: Option<Vec<String>>,
    pub permissions: Option<Vec<String>>,
    #[serde(default, deserialize_with = "crate::auth::service::sent")]
    pub org: Option<Option<String>>,
    pub app_metadata: Option<Value>,
    pub disabled: Option<bool>,
}

impl Change {
    /// Writes it down as the machine `id`, which is made when it is not there yet.
    pub async fn save(self, db: &dyn Executor, id: &str, by: Option<&str>) -> Result<Machine> {
        let name = self.name.as_deref().map(title).transpose()?;
        let kind = self.kind.as_deref().unwrap_or("service");
        if !["service", "agent"].contains(&kind) {
            return Err(unprocessable("kind is service or agent."));
        }
        if self.description.as_ref().is_some_and(|d| d.chars().count() > 500) {
            return Err(unprocessable("A description has at most 500 characters."));
        }
        if let Some(roles) = &self.roles {
            roles_exist(db, roles).await?;
        }
        if let Some(data) = &self.app_metadata {
            users::metadata(data)?;
        }
        let allowed = self.permissions.as_deref().map(permissions).transpose()?;
        let org: Option<i64> = match self.org.as_ref().and_then(|o| o.as_deref()) {
            None => None,
            Some(slug) => Some(
                db.maybe_value(sql!("SELECT id FROM auth.orgs WHERE slug = {slug}"))
                    .await?
                    .ok_or_else(|| unprocessable("There is no such organization."))?,
            ),
        };
        db.run(sql!(
            "INSERT INTO auth.machines (id, name, kind, created_by) SELECT {id}, {name}, {kind}, \
                {by} WHERE {name}::text IS NOT NULL ON CONFLICT (id) DO NOTHING"
        ))
        .await
        .map_err(taken)?;
        db.run(sql!(
            "UPDATE auth.machines SET name = coalesce({name}, name), \
                description = coalesce({self.description}, description), \
                roles = coalesce({self.roles}::text[], roles), \
                permissions = coalesce({allowed}::text[], permissions), \
                org_id = CASE WHEN {self.org.is_some()} THEN {org} ELSE org_id END, \
                app_metadata = coalesce({self.app_metadata}, app_metadata), \
                disabled_at = CASE {self.disabled}::bool WHEN true THEN \
                coalesce(disabled_at, now()) WHEN false THEN NULL ELSE disabled_at END \
                WHERE id = {id}"
        ))
        .await
        .map_err(taken)?;
        machine(db, id).await
    }
}

fn taken(error: ax1s_db::Error) -> Error {
    if error.code_str() == "unique" {
        Error::conflict("There is a machine of that name already.").code("already_exists")
    } else {
        error.into()
    }
}
