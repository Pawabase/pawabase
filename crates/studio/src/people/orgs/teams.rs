//! Teams: members of an organization together, perhaps with a role all of them get.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::people::orgs::Done;
use crate::people::orgs::members::ensure_role;
use crate::request::text;

/// Makes a team or changes it. Its role cannot be owner: being put in a team would then be enough to own the organization.
pub async fn save(studio: &Studio, id: i64, team: &str, body: Value) -> Result<Done> {
    auth::role_key(team)?;
    let role = body["role"].as_str().filter(|r| !r.is_empty());
    if role == Some("owner") {
        return Err(Error::invalid("A team cannot make its members owners."));
    }
    if let Some(role) = role {
        ensure_role(studio, id, role).await?;
    }
    studio
        .db()
        .await?
        .execute(
            "INSERT INTO auth.org_teams (org_id, slug, name, \
             description, role) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (org_id, slug) DO \
             UPDATE SET name = excluded.name, description = excluded.description, role = \
             excluded.role",
            &[
                &id,
                &team,
                &body["name"]
                    .as_str()
                    .filter(|n| !n.is_empty())
                    .unwrap_or(team),
                &text(&body, "description"),
                &role,
            ],
        )
        .await?;
    Ok(("team.updated", team.into(), json!({"role": role})))
}

/// Deletes a team. Its members stay in the organization.
pub async fn remove(studio: &Studio, id: i64, team: &str) -> Result<Done> {
    studio
        .db()
        .await?
        .execute(
            "DELETE FROM auth.org_teams WHERE org_id = $1 AND slug = $2",
            &[&id, &team],
        )
        .await?;
    Ok(("team.deleted", team.into(), json!({})))
}

/// Puts a member in a team. The database refuses somebody who is not a member.
pub async fn add_member(studio: &Studio, id: i64, team: &str, user: &str) -> Result<Done> {
    studio
        .db()
        .await?
        .execute(
            "INSERT INTO auth.org_team_members (org_id, team, user_id) \
             VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            &[&id, &team, &user],
        )
        .await
        .map_err(|_| Error::invalid("Only a member can be in a team."))?;
    Ok(("team.member_added", user.into(), json!({"team": team})))
}

/// Takes a member out of a team.
pub async fn remove_member(studio: &Studio, id: i64, team: &str, user: &str) -> Result<Done> {
    studio
        .db()
        .await?
        .execute(
            "DELETE FROM auth.org_team_members WHERE org_id = $1 AND \
             team = $2 AND user_id = $3",
            &[&id, &team, &user],
        )
        .await?;
    Ok(("team.member_removed", user.into(), json!({"team": team})))
}
