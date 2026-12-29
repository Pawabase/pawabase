//! An organization's email domains, and joining through one.

use ax1s_db::sql;
use ax1s_http::{Path, Status, delete, get, patch, post};
use serde::Deserialize;
use serde_json::{Value, json};
use std::time::Duration;

use crate::auth::{
    orgs::{DOMAINS, Domain, DomainSaid, Home, Place, not_there, note},
    service::{Body, Svc},
};
use crate::engine::{Ctx, Error, Json, Result};

/// `GET /auth/v1/orgs/{slug}/domains`: all of them, with the record that is still to add.
#[get("/auth/v1/orgs/{slug}/domains")]
pub async fn domains(svc: Svc, ctx: Ctx, slug: String) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, Some(DOMAINS)).await?;
    let all = Domain::all(&place.db, place.id()).await?;
    Ok(Json(json!({"data": all.iter().map(Domain::view).collect::<Vec<_>>()})))
}

/// A new one.
#[derive(Deserialize)]
pub struct New {
    domain: String,
    #[serde(flatten)]
    said: DomainSaid,
}

/// What a member may say: nobody proves a domain by saying so, or gives a role they do not cover.
async fn allowed(place: &Place, mut said: DomainSaid) -> Result<DomainSaid> {
    if !place.settings.orgs.domains {
        return Err(Error::forbidden("Organizations here have no domains of their own.")
            .code("domains_disabled"));
    }
    let roles = place.roles().await?;
    if let Some(role) = said.check(&roles)? {
        place.access.may_give(&place.settings.orgs, role)?;
    }
    said.verified = None;
    Ok(said)
}

/// `POST /auth/v1/orgs/{slug}/domains`: says a domain is the organization's own.
#[post("/auth/v1/orgs/{slug}/domains")]
pub async fn add_domain(
    svc: Svc,
    ctx: Ctx,
    slug: String,
    Body(new): Body<New>,
) -> Result<(Status, Json<Value>)> {
    let place = Place::enter(&svc, &ctx, &slug, Some(DOMAINS)).await?;
    let said = allowed(&place, new.said).await?;
    let tx = place.db.begin().await?;
    let made = Domain::add(&tx, place.id(), &new.domain, &said).await?;
    note(&tx, &place.access.org, &place.user, "domain_added", Some(&made.domain), json!({}))
        .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((Status::CREATED, Json(made.view())))
}

/// `POST /auth/v1/orgs/{slug}/domains/{domain}/verify`: looks for its record in DNS.
#[post("/auth/v1/orgs/{slug}/domains/{domain}/verify")]
pub async fn verify_domain(
    svc: Svc,
    ctx: Ctx,
    Path((slug, domain)): Path<(String, String)>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, Some(DOMAINS)).await?;
    svc.most("domain", &slug, 20, Duration::from_secs(60))?;
    let found = Domain::find(&place.db, place.id(), &domain).await?;
    if found.prove(&svc).await? {
        let (org, user) = (&place.access.org, &place.user);
        note(&place.db, org, user, "domain_verified", Some(&found.domain), json!({})).await?;
        svc.app.events.wake();
    }
    Ok(Json(Domain::find(&place.db, place.id(), &domain).await?.view()))
}

/// `PATCH /auth/v1/orgs/{slug}/domains/{domain}`: who joins through it, and as what.
#[patch("/auth/v1/orgs/{slug}/domains/{domain}")]
pub async fn change_domain(
    svc: Svc,
    ctx: Ctx,
    Path((slug, domain)): Path<(String, String)>,
    Body(said): Body<DomainSaid>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, Some(DOMAINS)).await?;
    let said = allowed(&place, said).await?;
    let tx = place.db.begin().await?;
    let found = Domain::find(&tx, place.id(), &domain).await?;
    let now = found.change(&tx, place.id(), &said).await?;
    let about = json!({"join": said.join, "role": said.role});
    note(&tx, &place.access.org, &place.user, "domain_changed", Some(&now.domain), about).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(now.view()))
}

/// `DELETE /auth/v1/orgs/{slug}/domains/{domain}`: lets it go. Its members stay.
#[delete("/auth/v1/orgs/{slug}/domains/{domain}")]
pub async fn remove_domain(
    svc: Svc,
    ctx: Ctx,
    Path((slug, domain)): Path<(String, String)>,
) -> Result<Status> {
    let place = Place::enter(&svc, &ctx, &slug, Some(DOMAINS)).await?;
    let tx = place.db.begin().await?;
    let found = Domain::find(&tx, place.id(), &domain).await?;
    found.remove(&tx).await?;
    note(&tx, &place.access.org, &place.user, "domain_removed", Some(&found.domain), json!({}))
        .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}

/// The organization someone can join by their address, when they are not in it.
async fn open_to(svc: &Svc, ctx: &Ctx) -> Result<Option<(Home, crate::auth::users::User)>> {
    let db = &svc.app.db;
    let user = svc.me(db, ctx).await?;
    if user.email_verified_at.is_none() {
        return Ok(None);
    }
    let Some(home) = Home::of(db, user.email.as_deref()).await? else { return Ok(None) };
    let inside: bool = db
        .value(sql!(
            "SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = {home.org.id} \
                AND user_id = {user.id})"
        ))
        .await?;
    Ok((home.who_joins != "off" && !inside).then_some((home, user)))
}

/// `GET /auth/v1/joinable-orgs`: organizations someone's address lets them join.
#[get("/auth/v1/joinable-orgs")]
pub async fn joinable(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let found: Vec<Value> = open_to(&svc, &ctx)
        .await?
        .iter()
        .map(|(home, _)| {
            json!({
                "slug": home.org.slug,
                "name": home.org.name,
                "domain": home.domain,
                "role": home.role,
            })
        })
        .collect();
    Ok(Json(json!({"data": found})))
}

/// `POST /auth/v1/joinable-orgs/{slug}/join`: joins one of them.
#[post("/auth/v1/joinable-orgs/{slug}/join")]
pub async fn join(svc: Svc, ctx: Ctx, slug: String) -> Result<Json<Value>> {
    let (home, user) = open_to(&svc, &ctx)
        .await?
        .filter(|(home, _)| home.org.slug == slug)
        .ok_or_else(not_there)?;
    let settings = svc.settings().await?;
    let about = json!({"domain": home.domain});
    svc.join(&settings, &home.org, &user, &home.role, about).await?;
    let place = Place::find(&svc, &ctx, &slug).await?;
    Ok(Json(place.access.view()))
}
