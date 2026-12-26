//! Inviting people.

use std::time::Duration;

use axum::{
    Json,
    extract::{Path, Query},
    http::StatusCode,
};
use chrono::{DateTime, Utc};
use kernel::{Ctx, Error, Result, crypto::sha256};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    codes::spent,
    mail::not_too_many,
    orgs::{Access, COLUMNS, Details, Place, Which, hold, not_there, note, role, roles_of, seat},
    service::{Body, Paging, Svc},
    users,
};

/// The role people get when none is named.
fn member() -> String {
    "member".into()
}

/// Whom to invite.
#[derive(Deserialize)]
pub struct Invite {
    email: String,
    #[serde(default = "member")]
    role: String,
    redirect_to: Option<String>,
}

/// `POST /auth/v1/orgs/{slug}/invitations`: sends an invitation, which works for a week. An earlier
/// one to the same address stops working.
pub async fn invite(
    svc: Svc,
    ctx: Ctx,
    Path(slug): Path<String>,
    Body(sent): Body<Invite>,
) -> Result<(StatusCode, Json<Value>)> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let email = users::email(&sent.email)?;
    let redirect = place.settings.redirect(sent.redirect_to.as_deref())?;
    place.access.may_give(
        &place.settings.orgs,
        role(&place.roles().await?, &sent.role)?,
    )?;
    svc.most("invite", &place.user.id, 50, Duration::from_secs(3600))?;
    not_too_many(&svc, &email)?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    seat(&tx, &access.org).await?;
    if tx
        .query_opt(
            "SELECT 1 FROM auth.org_members m \
                JOIN auth.users u ON u.id = m.user_id \
                WHERE m.org_id = $1 AND lower(u.email) = $2",
            &[&access.org.id, &email],
        )
        .await?
        .is_some()
    {
        return Err(Error::conflict("They are a member already.").code("already_member"));
    }
    tx.execute(
        "UPDATE auth.org_invitations SET revoked_at = now() \
            WHERE org_id = $1 AND lower(email) = $2 \
            AND accepted_at IS NULL AND revoked_at IS NULL",
        &[&access.org.id, &email],
    )
    .await?;
    let row = tx
        .query_one(
            "INSERT INTO auth.org_invitations (org_id, email, role, invited_by, \
                expires_at) VALUES ($1, $2, $3, $4, now() + interval '7 days') \
                RETURNING id, expires_at",
            &[&access.org.id, &email, &sent.role, &place.user.id],
        )
        .await?;
    let id: i64 = row.get(0);
    svc.queue_mail(
        &tx,
        "invitation",
        &email,
        json!({"invitation": id, "redirect_to": redirect}),
    )
    .await?;
    note(
        &tx,
        &access.org,
        &place.user,
        "member_invited",
        Some(&email),
        json!({"role": sent.role}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    svc.app.jobs.wake();
    Ok((
        StatusCode::CREATED,
        Json(json!({
            "id": id,
            "email": email,
            "role": sent.role,
            "expires_at": row.get::<_, DateTime<Utc>>(1),
        })),
    ))
}

/// `GET /auth/v1/orgs/{slug}/invitations`: those nobody has accepted yet.
pub async fn invitations(
    svc: Svc,
    ctx: Ctx,
    Path(slug): Path<String>,
    Query(paging): Query<Paging>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let (page, per_page) = paging.read();
    let rows = place
        .client
        .query(
            "SELECT id, email, role, expires_at, created_at, count(*) OVER () \
                FROM auth.org_invitations WHERE org_id = $1 \
                AND accepted_at IS NULL AND revoked_at IS NULL \
                AND expires_at > now() ORDER BY id DESC \
                LIMIT $2 OFFSET $3",
            &[&place.id(), &per_page, &((page - 1) * per_page)],
        )
        .await?;
    let data: Vec<Value> = rows
        .iter()
        .map(|r| {
            json!({
                "id": r.get::<_, i64>(0),
                "email": r.get::<_, String>(1),
                "role": r.get::<_, String>(2),
                "expires_at": r.get::<_, DateTime<Utc>>(3),
                "created_at": r.get::<_, DateTime<Utc>>(4),
            })
        })
        .collect();
    Ok(Json(json!({
        "page": page,
        "per_page": per_page,
        "total": rows.first().map_or(0, |r| r.get::<_, i64>(5)),
        "data": data,
    })))
}

/// `DELETE /auth/v1/orgs/{slug}/invitations/{id}`: takes one back.
pub async fn revoke(
    svc: Svc,
    ctx: Ctx,
    Path((slug, id)): Path<(String, i64)>,
) -> Result<StatusCode> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let tx = place.client.transaction().await?;
    let row = tx
        .query_opt(
            "UPDATE auth.org_invitations SET revoked_at = now() \
                WHERE id = $1 AND org_id = $2 AND accepted_at IS NULL \
                AND revoked_at IS NULL RETURNING email",
            &[&id, &place.access.org.id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such invitation."))?;
    note(
        &tx,
        &place.access.org,
        &place.user,
        "invitation_revoked",
        Some(row.get(0)),
        json!({}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

/// The token from the mail.
#[derive(Deserialize)]
pub struct Accept {
    token: String,
}

/// `POST /auth/v1/invitations/accept`: joins. The token was in the mail, and the account has that
/// mail's address: both have to be so.
pub async fn accept(svc: Svc, ctx: Ctx, Body(sent): Body<Accept>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    let settings = svc.settings().await?;
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            &format!(
                "SELECT {COLUMNS}, i.email, i.role \
                    FROM auth.org_invitations i JOIN auth.orgs o ON o.id = i.org_id \
                    WHERE i.hash = $1 AND i.accepted_at IS NULL \
                    AND i.revoked_at IS NULL AND i.expires_at > now() FOR UPDATE OF o"
            ),
            &[&sha256(&sent.token)],
        )
        .await?
        .ok_or_else(spent)?;
    let (org, email, given): (_, String, String) = (Details::read(&row), row.get(9), row.get(10));
    if !user
        .email
        .as_deref()
        .is_some_and(|mine| mine.eq_ignore_ascii_case(&email))
    {
        return Err(Error::forbidden(
            "This invitation is for another address. Sign in with the one it was sent to.",
        )
        .code("wrong_account"));
    }
    if org.suspended_at.is_some() {
        return Err(Error::conflict("This organization is suspended.").code("org_suspended"));
    }
    seat(&tx, &org).await?;
    if tx
        .execute(
            "UPDATE auth.org_invitations SET accepted_at = now() \
                WHERE hash = $1 AND accepted_at IS NULL \
                AND revoked_at IS NULL",
            &[&sha256(&sent.token)],
        )
        .await?
        == 0
    {
        return Err(spent());
    }
    // the role may be gone since
    let given = if roles_of(&tx, &settings.orgs, org.id)
        .await?
        .iter()
        .any(|r| r.key == given)
    {
        given
    } else {
        member()
    };
    if tx
        .execute(
            "INSERT INTO auth.org_members (org_id, user_id, role) \
                VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            &[&org.id, &user.id, &given],
        )
        .await?
        == 0
    {
        return Err(Error::conflict("You are a member already.").code("already_member"));
    }
    note(
        &tx,
        &org,
        &user,
        "member_joined",
        Some(&user.id),
        json!({"role": given}),
    )
    .await?;
    let access = Access::find(&tx, &settings.orgs, Which::Id(org.id), &user.id)
        .await?
        .ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(access.view()))
}
