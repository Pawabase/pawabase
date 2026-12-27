//! Teams: groups of members, who may get a role through their team.

use crate::engine::{Error, Result};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use serde_json::{Value, json};
use tokio_postgres::Row;

use super::{
    access::Access,
    roles::{OWNER, Role, role},
};
use crate::auth::{config, service::unprocessable};

/// What [`team_view`] needs, from `auth.org_teams t`.
pub const TEAM: &str = "t.slug, t.name, t.description, t.role, (SELECT count(*) FROM \
    auth.org_team_members m WHERE m.org_id = t.org_id AND m.team = t.slug), \
    t.created_at";

/// As apps see it.
pub fn team_view(row: &Row) -> Value {
    json!({
        "slug": row.get::<_, String>(0),
        "name": row.get::<_, String>(1),
        "description": row.get::<_, String>(2),
        "role": row.get::<_, Option<String>>(3),
        "members": row.get::<_, i64>(4),
        "created_at": row.get::<_, DateTime<Utc>>(5),
    })
}

/// The answer when there is no such team.
pub fn no_team() -> Error {
    Error::not_found("There is no such team.")
}

/// The role a team gives its members, if any, or a 404.
pub async fn team_role(
    client: &impl GenericClient,
    org: i64,
    team: &str,
) -> Result<Option<String>> {
    Ok(client
        .query_opt(
            "SELECT role FROM auth.org_teams WHERE org_id = $1 AND slug = $2",
            &[&org, &team],
        )
        .await?
        .ok_or_else(no_team)?
        .get(0))
}

/// Its members get a team's role too, so giving it one, or putting someone in, is giving out what
/// the role allows.
pub fn may_give_through(
    access: &Access,
    settings: &config::Settings,
    roles: &[Role],
    key: Option<&str>,
) -> Result<()> {
    let Some(key) = key else { return Ok(()) };
    if key == OWNER {
        return Err(unprocessable("A team cannot make its members owners."));
    }
    access.may_give(&settings.orgs, role(roles, key)?)
}
