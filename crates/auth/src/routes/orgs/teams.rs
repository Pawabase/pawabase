//! Teams, and who is in them.

use axum::{Json, extract::Path, http::StatusCode};
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    orgs::{
        Place, TEAM, check_slug, hold, may_change, may_give_through, no_team, note, team_role,
        team_view,
    },
    service::{Body, Svc, title},
};

/// How many one organization may have.
const MOST_TEAMS: i64 = 200;

/// `GET /auth/v1/orgs/{slug}/teams`: all of them.
pub async fn teams(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, None).await?;
    let data: Vec<Value> = place
        .client
        .query(
            &format!(
                "SELECT {TEAM} FROM auth.org_teams t \
                    WHERE t.org_id = $1 ORDER BY t.name, t.slug"
            ),
            &[&place.id()],
        )
        .await?
        .iter()
        .map(team_view)
        .collect();
    Ok(Json(json!({"data": data})))
}

/// What a new one needs.
#[derive(Deserialize)]
pub struct NewTeam {
    slug: String,
    name: String,
    #[serde(default)]
    description: String,
    role: Option<String>,
}

/// `POST /auth/v1/orgs/{slug}/teams`: makes one.
pub async fn create_team(
    svc: Svc,
    ctx: Ctx,
    Path(org): Path<String>,
    Body(new): Body<NewTeam>,
) -> Result<(StatusCode, Json<Value>)> {
    let mut place = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    check_slug(&new.slug)?;
    let (name, description) = (
        title(&new.name)?,
        new.description.chars().take(500).collect::<String>(),
    );
    may_give_through(
        &place.access,
        &place.settings,
        &place.roles().await?,
        new.role.as_deref(),
    )?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    let there: i64 = tx
        .query_one(
            "SELECT count(*) FROM auth.org_teams WHERE org_id = $1",
            &[&access.org.id],
        )
        .await?
        .get(0);
    if there >= MOST_TEAMS {
        return Err(
            Error::conflict(format!("An organization has at most {MOST_TEAMS} teams."))
                .code("team_limit"),
        );
    }
    let row = tx
        .query_opt(
            "INSERT INTO auth.org_teams (org_id, slug, name, description, role) \
                VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING \
                RETURNING slug, name, description, role, 0::bigint, created_at",
            &[&access.org.id, &new.slug, &name, &description, &new.role],
        )
        .await?
        .ok_or_else(|| Error::conflict("There is a team with that slug.").code("slug_taken"))?;
    note(
        &tx,
        &access.org,
        &place.user,
        "team_created",
        Some(&new.slug),
        json!({"role": new.role}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(team_view(&row))))
}

/// What changes. A `role` of null takes the role away.
#[derive(Deserialize)]
pub struct TeamChange {
    name: Option<String>,
    description: Option<String>,
    #[serde(default, deserialize_with = "crate::service::sent")]
    role: Option<Option<String>>,
}

/// `PATCH /auth/v1/orgs/{slug}/teams/{team}`: changes one.
pub async fn update_team(
    svc: Svc,
    ctx: Ctx,
    Path((org, team)): Path<(String, String)>,
    Body(change): Body<TeamChange>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let (name, description) = (
        change.name.as_deref().map(title).transpose()?,
        change
            .description
            .map(|d| d.chars().take(500).collect::<String>()),
    );
    let roles = place.roles().await?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    if let Some(new) = &change.role {
        may_change(
            &access,
            &place.settings,
            &roles,
            team_role(&tx, access.org.id, &team)
                .await?
                .as_deref()
                .unwrap_or_default(),
        )?;
        may_give_through(&access, &place.settings, &roles, new.as_deref())?;
    }
    let row = tx
        .query_opt(
            &format!(
                "UPDATE auth.org_teams t SET name = coalesce($3, name), \
                    description = coalesce($4, description), role = CASE WHEN $5 THEN $6 ELSE \
                    role END WHERE org_id = $1 AND slug = $2 \
                    RETURNING {TEAM}"
            ),
            &[
                &access.org.id,
                &team,
                &name,
                &description,
                &change.role.is_some(),
                &change.role.clone().flatten(),
            ],
        )
        .await?
        .ok_or_else(no_team)?;
    note(
        &tx,
        &access.org,
        &place.user,
        "team_changed",
        Some(&team),
        json!({"role": change.role}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(team_view(&row)))
}

/// `DELETE /auth/v1/orgs/{slug}/teams/{team}`: deletes one. Its members stay in the organization.
pub async fn delete_team(
    svc: Svc,
    ctx: Ctx,
    Path((org, team)): Path<(String, String)>,
) -> Result<StatusCode> {
    let mut place = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let tx = place.client.transaction().await?;
    if tx
        .execute(
            "DELETE FROM auth.org_teams WHERE org_id = $1 AND slug = $2",
            &[&place.access.org.id, &team],
        )
        .await?
        == 0
    {
        return Err(no_team());
    }
    note(
        &tx,
        &place.access.org,
        &place.user,
        "team_deleted",
        Some(&team),
        json!({}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
