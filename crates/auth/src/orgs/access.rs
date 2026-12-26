//! What one member may do in one organization.

use std::collections::BTreeSet;

use deadpool_postgres::GenericClient;
use kernel::{Error, Org, Result};
use serde_json::{Value, json};

use super::{
    details::{COLUMNS, Details},
    permissions::expand,
    roles::{OWNER, Role, roles_of},
};
use crate::config::Orgs;

/// One member's place in one organization.
#[derive(Clone, Debug)]
pub struct Access {
    pub org: Details,
    pub role: String,
    pub permissions: BTreeSet<String>,
    pub teams: Vec<String>,
}

impl Access {
    /// Someone's place, or nothing when they are not a member.
    ///
    /// The role they have and the roles of their teams count together. A team never makes anyone an
    /// owner.
    pub async fn find(
        client: &impl GenericClient,
        orgs: &Orgs,
        which: Which<'_>,
        user: &str,
    ) -> Result<Option<Self>> {
        let sql = |by: &str| {
            format!(
                "SELECT {COLUMNS}, m.role, ARRAY(SELECT team FROM auth.org_team_members t \
                    WHERE t.org_id = o.id AND t.user_id = m.user_id ORDER BY 1), \
                    ARRAY(SELECT DISTINCT t.role FROM auth.org_team_members tm JOIN \
                    auth.org_teams t ON t.org_id = tm.org_id AND t.slug = tm.team WHERE tm.org_id \
                    = o.id AND tm.user_id = m.user_id AND t.role IS NOT NULL) \
                    FROM auth.orgs o JOIN auth.org_members m ON m.org_id = o.id \
                    WHERE {by} AND m.user_id = $2"
            )
        };
        let row = match which {
            Which::Slug(slug) => {
                client
                    .query_opt(
                        &client.prepare_cached(&sql("o.slug = $1")).await?,
                        &[&slug, &user],
                    )
                    .await?
            }
            Which::Id(id) => {
                client
                    .query_opt(
                        &client.prepare_cached(&sql("o.id = $1")).await?,
                        &[&id, &user],
                    )
                    .await?
            }
        };
        let Some(row) = row else { return Ok(None) };
        let (org, role, teams, from_teams): (_, String, _, Vec<String>) =
            (Details::read(&row), row.get(9), row.get(10), row.get(11));
        let roles = roles_of(client, orgs, org.id).await?;
        let mut permissions = BTreeSet::new();
        for role_held in roles
            .iter()
            .filter(|r| r.key == role || r.key != OWNER && from_teams.contains(&r.key))
        {
            permissions.extend(expand(orgs, &role_held.permissions));
        }
        if permissions.contains("*") {
            permissions = BTreeSet::from(["*".into()]);
        }
        Ok(Some(Self {
            org,
            role,
            permissions,
            teams,
        }))
    }

    /// Whether they own it.
    pub fn is_owner(&self) -> bool {
        self.role == OWNER
    }

    /// Whether they may do this.
    pub fn can(&self, permission: &str) -> bool {
        self.permissions.contains("*") || self.permissions.contains(permission)
    }

    /// Whether they may do all of this.
    pub fn covers(&self, wanted: &BTreeSet<String>) -> bool {
        self.permissions.contains("*")
            || !wanted.contains("*") && wanted.is_subset(&self.permissions)
    }

    /// Whether a session with this assurance may work in it now.
    pub fn usable(&self, aal: &str) -> Result<()> {
        if self.org.suspended_at.is_some() {
            return Err(Error::conflict("This organization is suspended.").code("org_suspended"));
        }
        if self.org.require_mfa && aal != "aal2" {
            return Err(Error::conflict(
                "This organization asks for a second step when signing in.",
            )
            .code("org_mfa_required"));
        }
        Ok(())
    }

    /// What their access token says about it.
    pub fn claims(&self) -> Org {
        Org {
            id: self.org.id.to_string(),
            slug: self.org.slug.clone(),
            role: self.role.clone(),
            permissions: self.permissions.iter().cloned().collect(),
            teams: self.teams.clone(),
        }
    }

    /// The organization as this member sees it.
    pub fn view(&self) -> Value {
        let mut view = self.org.view();
        view["role"] = json!(self.role);
        view["permissions"] = json!(self.permissions);
        view["my_teams"] = json!(self.teams);
        view
    }

    /// Refuses giving someone a role that allows more than the giver may do.
    pub fn may_give(&self, orgs: &Orgs, role: &Role) -> Result<()> {
        if role.key == OWNER && !self.is_owner() {
            return Err(Error::forbidden("Only an owner can make someone an owner."));
        }
        if !self.covers(&expand(orgs, &role.permissions)) {
            return Err(Error::forbidden(
                "That role allows more than you may do yourself.",
            ));
        }
        Ok(())
    }
}

/// How an organization is named: by an app, or by a session.
pub enum Which<'a> {
    Slug(&'a str),
    Id(i64),
}
