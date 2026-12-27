//! Who is in a team.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result};
use ax1s_http::{Path, Query, Status, delete, get, put};
use serde_json::{Value, json};

use crate::auth::{
    orgs::{Find, Place, hold, may_give_through, members_of, note, role_held, team_role},
    service::Svc,
};

/// `GET /auth/v1/orgs/{slug}/teams/{team}/members`: who is in it.
#[get("/auth/v1/orgs/{slug}/teams/{team}/members")]
pub async fn team_members(
    svc: Svc,
    ctx: Ctx,
    Path((org, team)): Path<(String, String)>,
    Query(find): Query<Find>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &org, None).await?;
    team_role(&place.client, place.id(), &team).await?;
    members_of(&place.client, place.id(), Some(&team), &find).await.map(Json)
}

/// `PUT /auth/v1/orgs/{slug}/teams/{team}/members/{user}`: puts a member in it. They get the team's
/// role too, so it takes someone who may give that.
#[put("/auth/v1/orgs/{slug}/teams/{team}/members/{user}")]
pub async fn add_to_team(
    svc: Svc,
    ctx: Ctx,
    Path((org, team, member)): Path<(String, String, String)>,
) -> Result<Status> {
    let mut place = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let roles = place.roles().await?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    let through = team_role(&tx, access.org.id, &team).await?;
    // a role the project no longer has allows nothing
    may_give_through(
        &access,
        &place.settings,
        &roles,
        through.as_deref().filter(|key| roles.iter().any(|r| r.key == *key)),
    )?;
    role_held(&tx, access.org.id, &member).await?;
    if tx
        .execute(
            "INSERT INTO auth.org_team_members (org_id, team, user_id) \
                VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            &[&access.org.id, &team, &member],
        )
        .await?
        == 1
    {
        note(
            &tx,
            &access.org,
            &place.user,
            "team_member_added",
            Some(&member),
            json!({"team": team}),
        )
        .await?;
    }
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}

/// `DELETE /auth/v1/orgs/{slug}/teams/{team}/members/{user}`: takes one out.
#[delete("/auth/v1/orgs/{slug}/teams/{team}/members/{user}")]
pub async fn remove_from_team(
    svc: Svc,
    ctx: Ctx,
    Path((org, team, member)): Path<(String, String, String)>,
) -> Result<Status> {
    let mut place = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let tx = place.client.transaction().await?;
    if tx
        .execute(
            "DELETE FROM auth.org_team_members \
                WHERE org_id = $1 AND team = $2 \
                AND user_id = $3",
            &[&place.access.org.id, &team, &member],
        )
        .await?
        == 0
    {
        return Err(Error::not_found("They are not in that team."));
    }
    note(
        &tx,
        &place.access.org,
        &place.user,
        "team_member_removed",
        Some(&member),
        json!({"team": team}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}
