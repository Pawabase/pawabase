//! Who is in an organization.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result};
use ax1s_http::{Path, Query, Status, delete, get, post, put};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    orgs::{
        Find, OWNER, Place, another_owner, hold, may_change, members_of, note, role, role_held,
    },
    service::{Body, Svc, unprocessable},
};

/// `GET /auth/v1/orgs/{slug}/members`: a page of members, with their teams.
#[get("/auth/v1/orgs/{slug}/members")]
pub async fn members(
    svc: Svc,
    ctx: Ctx,
    slug: String,
    Query(find): Query<Find>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, None).await?;
    members_of(&place.client, place.id(), None, &find).await.map(Json)
}

/// The new role.
#[derive(Deserialize)]
pub struct Given {
    role: String,
}

/// `PUT /auth/v1/orgs/{slug}/members/{user}`: gives a member another role.
#[put("/auth/v1/orgs/{slug}/members/{user}")]
pub async fn set_role(
    svc: Svc,
    ctx: Ctx,
    Path((slug, member)): Path<(String, String)>,
    Body(sent): Body<Given>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:members.manage")).await?;
    let roles = place.roles().await?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    let held = role_held(&tx, access.org.id, &member).await?;
    may_change(&access, &place.settings, &roles, &held)?;
    access.may_give(&place.settings.orgs, role(&roles, &sent.role)?)?;
    if held == OWNER && sent.role != OWNER {
        another_owner(&tx, access.org.id, &member).await?;
    }
    tx.execute(
        "UPDATE auth.org_members SET role = $3 WHERE org_id = $1 AND user_id = $2",
        &[&access.org.id, &member, &sent.role],
    )
    .await?;
    note(
        &tx,
        &access.org,
        &place.user,
        "member_changed",
        Some(&member),
        json!({"from": held, "to": sent.role}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"user_id": member, "role": sent.role})))
}

/// `DELETE /auth/v1/orgs/{slug}/members/{user}`: removes a member. Anyone may leave, whatever they
/// may do there; the last owner may not.
#[delete("/auth/v1/orgs/{slug}/members/{user}")]
pub async fn remove_member(
    svc: Svc,
    ctx: Ctx,
    Path((slug, member)): Path<(String, String)>,
) -> Result<Status> {
    // anyone may leave, whatever they may do here
    let leaving = ctx.user()?.id == member;
    let mut place = if leaving {
        Place::find(&svc, &ctx, &slug).await?
    } else {
        Place::enter(&svc, &ctx, &slug, Some("org:members.manage")).await?
    };
    let roles = place.roles().await?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    let held = role_held(&tx, access.org.id, &member).await?;
    if !leaving {
        may_change(&access, &place.settings, &roles, &held)?;
    }
    if held == OWNER {
        another_owner(&tx, access.org.id, &member).await?;
    }
    tx.execute(
        "DELETE FROM auth.org_members WHERE org_id = $1 AND user_id = $2",
        &[&access.org.id, &member],
    )
    .await?;
    tx.execute(
        "UPDATE auth.sessions SET org_id = NULL WHERE user_id = $1 AND org_id = $2",
        &[&member, &access.org.id],
    )
    .await?;
    note(
        &tx,
        &access.org,
        &place.user,
        if leaving { "member_left" } else { "member_removed" },
        Some(&member),
        json!({"role": held}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}

/// To whom, and which role to keep.
#[derive(Deserialize)]
pub struct Transfer {
    user_id: String,
    keep_role: Option<String>,
}

/// `POST /auth/v1/orgs/{slug}/transfer`: hands the organization to another member.
#[post("/auth/v1/orgs/{slug}/transfer")]
pub async fn transfer(
    svc: Svc,
    ctx: Ctx,
    slug: String,
    Body(sent): Body<Transfer>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &slug, None).await?;
    svc.second_step(&ctx, &place.user)?;
    if !place.access.is_owner() {
        return Err(Error::forbidden("Only an owner can do that.").code("org_permission_needed"));
    }
    if sent.user_id == place.user.id {
        return Err(unprocessable("Name another member."));
    }
    let keep = sent.keep_role.unwrap_or_else(|| "admin".into());
    role(&place.roles().await?, &keep)?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    role_held(&tx, access.org.id, &sent.user_id).await?;
    tx.execute(
        "UPDATE auth.org_members SET role = CASE WHEN user_id = $2 THEN $4 ELSE $5 \
            END WHERE org_id = $1 AND user_id IN ($2, $3)",
        &[&access.org.id, &sent.user_id, &place.user.id, &OWNER, &keep],
    )
    .await?;
    note(&tx, &access.org, &place.user, "transferred", Some(&sent.user_id), json!({"kept": keep}))
        .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"owner": sent.user_id, "your_role": keep})))
}
