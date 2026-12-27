//! Inviting people.

use crate::engine::Json;
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Query, Status, delete, get, post};
use std::time::Duration;

use crate::engine::{Ctx, Error, Result, crypto::sha256};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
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
#[post("/auth/v1/orgs/{slug}/invitations")]
pub async fn invite(
    svc: Svc,
    ctx: Ctx,
    slug: String,
    Body(sent): Body<Invite>,
) -> Result<(Status, Json<Value>)> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let email = users::email(&sent.email)?;
    let redirect = place.settings.redirect(sent.redirect_to.as_deref())?;
    place.access.may_give(&place.settings.orgs, role(&place.roles().await?, &sent.role)?)?;
    svc.most("invite", &place.user.id, 50, Duration::from_secs(3600))?;
    not_too_many(&svc, &email)?;
    let tx = place.db.begin().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    seat(&tx, &access.org).await?;
    if tx
        .maybe::<Record>(sql!(
            "SELECT 1 FROM auth.org_members m \
                JOIN auth.users u ON u.id = m.user_id \
                WHERE m.org_id = {access.org.id} AND lower(u.email) = {email}"
        ))
        .await?
        .is_some()
    {
        return Err(Error::conflict("They are a member already.").code("already_member"));
    }
    tx.run(sql!(
        "UPDATE auth.org_invitations SET revoked_at = now() \
            WHERE org_id = {access.org.id} AND lower(email) = {email} \
            AND accepted_at IS NULL AND revoked_at IS NULL"
    ))
    .await?;
    let row = tx
        .one::<Record>(sql!("INSERT INTO auth.org_invitations (org_id, email, role, invited_by, \
                expires_at) VALUES ({access.org.id}, {email}, {sent.role}, {place.user.id}, now() + interval '7 days') \
                RETURNING id, expires_at"))
        .await?;
    let id: i64 = row.get(0);
    svc.queue_mail(&tx, "invitation", &email, json!({"invitation": id, "redirect_to": redirect}))
        .await?;
    note(&tx, &access.org, &place.user, "member_invited", Some(&email), json!({"role": sent.role}))
        .await?;
    tx.commit().await?;
    svc.app.events.wake();
    svc.app.jobs.wake();
    Ok((
        Status::CREATED,
        Json(json!({
            "id": id,
            "email": email,
            "role": sent.role,
            "expires_at": row.get::<_, DateTime<Utc>>(1),
        })),
    ))
}

/// `GET /auth/v1/orgs/{slug}/invitations`: those nobody has accepted yet.
#[get("/auth/v1/orgs/{slug}/invitations")]
pub async fn invitations(
    svc: Svc,
    ctx: Ctx,
    slug: String,
    Query(paging): Query<Paging>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let (page, per_page) = paging.read();
    let rows = place
        .db
        .all::<Record>(sql!(
            "SELECT id, email, role, expires_at, created_at, count(*) OVER () \
                FROM auth.org_invitations WHERE org_id = {place.id()} \
                AND accepted_at IS NULL AND revoked_at IS NULL \
                AND expires_at > now() ORDER BY id DESC \
                LIMIT {per_page} OFFSET {(page - 1) * per_page}"
        ))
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
#[delete("/auth/v1/orgs/{slug}/invitations/{id}")]
pub async fn revoke(svc: Svc, ctx: Ctx, slug: String, id: i64) -> Result<Status> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let tx = place.db.begin().await?;
    let row = tx
        .maybe::<Record>(sql!(
            "UPDATE auth.org_invitations SET revoked_at = now() \
                WHERE id = {id} AND org_id = {place.access.org.id} AND accepted_at IS NULL \
                AND revoked_at IS NULL RETURNING email"
        ))
        .await?
        .ok_or_else(|| Error::not_found("There is no such invitation."))?;
    note(
        &tx,
        &place.access.org,
        &place.user,
        "invitation_revoked",
        Some(&row.get::<_, String>(0)),
        json!({}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}

/// The token from the mail.
#[derive(Deserialize)]
pub struct Accept {
    token: String,
}

/// `POST /auth/v1/invitations/accept`: joins. The token was in the mail, and the account has that
/// mail's address: both have to be so.
#[post("/auth/v1/invitations/accept")]
pub async fn accept(svc: Svc, ctx: Ctx, Body(sent): Body<Accept>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    let settings = svc.settings().await?;
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    let tx = db.begin().await?;
    let row = tx
        .maybe::<Record>(Sql::numbered(
            format!(
                "SELECT {COLUMNS}, i.email, i.role \
                    FROM auth.org_invitations i JOIN auth.orgs o ON o.id = i.org_id \
                    WHERE i.hash = $1 AND i.accepted_at IS NULL \
                    AND i.revoked_at IS NULL AND i.expires_at > now() FOR UPDATE OF o"
            ),
            &[&sha256(&sent.token)],
        ))
        .await?
        .ok_or_else(spent)?;
    let (org, email, given): (_, String, String) = (Details::read(&row), row.get(9), row.get(10));
    if !user.email.as_deref().is_some_and(|mine| mine.eq_ignore_ascii_case(&email)) {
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
        .run(sql!(
            "UPDATE auth.org_invitations SET accepted_at = now() \
                WHERE hash = {sha256(&sent.token)} AND accepted_at IS NULL \
                AND revoked_at IS NULL"
        ))
        .await?
        == 0
    {
        return Err(spent());
    }
    // the role may be gone since
    let given = if roles_of(&tx, &settings.orgs, org.id).await?.iter().any(|r| r.key == given) {
        given
    } else {
        member()
    };
    if tx
        .run(sql!(
            "INSERT INTO auth.org_members (org_id, user_id, role) \
                VALUES ({org.id}, {user.id}, {given}) ON CONFLICT DO NOTHING"
        ))
        .await?
        == 0
    {
        return Err(Error::conflict("You are a member already.").code("already_member"));
    }
    note(&tx, &org, &user, "member_joined", Some(&user.id), json!({"role": given})).await?;
    let access = Access::find(&tx, &settings.orgs, Which::Id(org.id), &user.id)
        .await?
        .ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(access.view()))
}
