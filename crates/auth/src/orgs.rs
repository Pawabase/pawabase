//! Organizations: what members do in them. What a role allows is in `org_access`.
//!
//! Whatever counts owners or seats holds the organization's row while it does, so two changes at once cannot both slip through.

use std::{sync::Arc, time::Duration};
use axum::{Json, Router, extract::{Path, Query}, http::StatusCode, routing::{get, patch, post, put}};
use chrono::{DateTime, Utc};
use deadpool_postgres::{GenericClient, Object};
use kernel::{App, Ctx, Error, Result, crypto::sha256, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{codes::spent, config, mail::not_too_many, org_access::{self, Access, COLUMNS, Details, OWNER, Which, check_permissions, project_roles, role, role_key, roles_of}, service::{Body, Paging, Svc, sent, unprocessable}, users::{self, User}};

const MOST_TEAMS: i64 = 200;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/orgs", get(list).post(create)).route("/auth/v1/orgs/{slug}", get(read).patch(update).delete(delete))
        .route("/auth/v1/orgs/{slug}/members", get(members)).route("/auth/v1/orgs/{slug}/members/{user}", put(set_role).delete(remove_member)).route("/auth/v1/orgs/{slug}/transfer", post(transfer))
        .route("/auth/v1/orgs/{slug}/roles", get(roles)).route("/auth/v1/orgs/{slug}/roles/{key}", put(save_role).delete(delete_role)).route("/auth/v1/orgs/{slug}/permissions", get(permissions))
        .route("/auth/v1/orgs/{slug}/invitations", get(invitations).post(invite)).route("/auth/v1/orgs/{slug}/invitations/{id}", axum::routing::delete(revoke)).route("/auth/v1/invitations/accept", post(accept))
        .route("/auth/v1/orgs/{slug}/teams", get(teams).post(create_team)).route("/auth/v1/orgs/{slug}/teams/{team}", patch(update_team).delete(delete_team))
        .route("/auth/v1/orgs/{slug}/teams/{team}/members", get(team_members)).route("/auth/v1/orgs/{slug}/teams/{team}/members/{user}", put(add_to_team).delete(remove_from_team))
        .route("/auth/v1/orgs/{slug}/security", patch(security)).route("/auth/v1/orgs/{slug}/audit", get(audit))
}

/// Someone at work in one of their organizations.
struct Place { client: Object, settings: Arc<config::Settings>, user: User, access: Access }
fn not_there() -> Error { Error::not_found("You are not in that organization.").code("org_not_found") }
impl Place {
    /// Whoever is not in it is told the same as when there is no such organization.
    async fn find(svc: &Svc, ctx: &Ctx, slug: &str) -> Result<Self> {
        let settings = svc.settings().await?;
        let client = svc.app.db().await?;
        let user = svc.me(&client, ctx).await?;
        let access = Access::find(&client, &settings.orgs, Which::Slug(slug), &user.id).await?.ok_or_else(not_there)?;
        Ok(Self { client, settings, user, access })
    }
    async fn enter(svc: &Svc, ctx: &Ctx, slug: &str, permission: Option<&str>) -> Result<Self> {
        let place = Self::find(svc, ctx, slug).await?;
        place.access.usable(&ctx.user()?.aal)?;
        if let Some(needed) = permission && !place.access.can(needed) { return Err(Error::forbidden("Your role here does not allow that.").code("org_permission_needed").details(json!({"permission": needed}))); }
        Ok(place)
    }
    fn id(&self) -> i64 { self.access.org.id }
    /// The roles there are here, for giving someone one.
    async fn roles(&self) -> Result<Vec<org_access::Role>> { roles_of(&self.client, &self.settings.orgs, self.id()).await }
}
/// Holds the organization, and reads again what the person may do: it may have changed while waiting.
async fn hold(client: &impl GenericClient, settings: &config::Settings, access: &Access, user: &User) -> Result<Access> {
    client.query_opt("SELECT 1 FROM auth.orgs WHERE id = $1 FOR UPDATE", &[&access.org.id]).await?.ok_or_else(not_there)?;
    let now = Access::find(client, &settings.orgs, Which::Id(access.org.id), &user.id).await?.ok_or_else(not_there)?;
    if now.role != access.role || now.permissions != access.permissions { return Err(Error::conflict("Your role here just changed. Try again.").code("try_again")); }
    Ok(now)
}
/// Writes down what happened, for the organization and for the project's functions.
async fn note(client: &impl GenericClient, org: &Details, user: &User, action: &str, target: Option<&str>, data: Value) -> Result<()> {
    client.execute("INSERT INTO auth.org_audit (org_id, action, actor, actor_email, target, data) VALUES ($1, $2, $3, $4, $5, $6)", &[&org.id, &action, &user.id, &user.email, &target, &data]).await?;
    Events::emit(client, &format!("auth.org.{action}"), &json!({"org_id": org.id, "org": org.slug, "target": target, "details": data}), Some(&user.id), 0).await?;
    Ok(())
}

async fn list(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let mut data = Vec::new();
    for row in client.query("SELECT m.org_id FROM auth.org_members m JOIN auth.orgs o ON o.id = m.org_id WHERE m.user_id = $1 ORDER BY o.name, o.id LIMIT 200", &[&user.id]).await? {
        if let Some(access) = Access::find(&client, &settings.orgs, Which::Id(row.get(0)), &user.id).await? { data.push(access.view()); }
    }
    Ok(Json(json!({"data": data})))
}
fn slug(given: &str) -> Result<()> {
    let good = (2..=63).contains(&given.len()) && !given.starts_with('-') && given.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-');
    if good { Ok(()) } else { Err(unprocessable("A slug is 2 to 63 lowercase letters, digits and dashes.").details(json!([{"field": "slug", "message": "must be 2 to 63 lowercase letters, digits and dashes"}]))) }
}
pub fn title(given: &str) -> Result<String> { let name = users::name(given)?; if name.is_empty() { Err(unprocessable("A name is needed.")) } else { Ok(name) } }

#[derive(Deserialize)] struct New { slug: String, name: String, metadata: Option<Value> }
async fn create(svc: Svc, ctx: Ctx, Body(sent): Body<New>) -> Result<(StatusCode, Json<Value>)> {
    let settings = svc.settings().await?;
    if !settings.orgs.create { return Err(Error::forbidden("Only the project's own servers make organizations here.").code("org_creation_disabled")); }
    slug(&sent.slug)?;
    let (name, metadata) = (title(&sent.name)?, sent.metadata.unwrap_or_else(|| json!({})));
    users::metadata(&metadata)?;
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    if user.anonymous { return Err(Error::conflict("A guest makes a full account first.").code("anonymous")); }
    let tx = client.transaction().await?;
    tx.query_one("SELECT 1 FROM auth.users WHERE id = $1 FOR UPDATE", &[&user.id]).await?;
    let made: i64 = tx.query_one("SELECT count(*) FROM auth.orgs WHERE created_by = $1", &[&user.id]).await?.get(0);
    if made >= settings.orgs.max_per_user { return Err(Error::conflict(format!("You can make at most {} organizations.", settings.orgs.max_per_user)).code("org_limit")); }
    let row = tx.query_opt(&format!("INSERT INTO auth.orgs AS o (slug, name, metadata, created_by) VALUES ($1, $2, $3, $4) ON CONFLICT (slug) DO NOTHING RETURNING {COLUMNS}"), &[&sent.slug, &name, &metadata, &user.id]).await?
        .ok_or_else(|| Error::conflict("That slug is taken.").code("slug_taken").details(json!([{"field": "slug", "message": "is taken"}])))?;
    let org = Details::read(&row);
    tx.execute("INSERT INTO auth.org_members (org_id, user_id, role) VALUES ($1, $2, $3)", &[&org.id, &user.id, &OWNER]).await?;
    note(&tx, &org, &user, "created", None, json!({"name": name})).await?;
    let access = Access::find(&tx, &settings.orgs, Which::Id(org.id), &user.id).await?.ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(access.view())))
}
async fn read(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> { Ok(Json(Place::enter(&svc, &ctx, &slug, None).await?.access.view())) }
#[derive(Deserialize)] struct Change { name: Option<String>, metadata: Option<Value> }
async fn update(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Body(sent): Body<Change>) -> Result<Json<Value>> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:update")).await?;
    let name = sent.name.as_deref().map(title).transpose()?;
    if let Some(metadata) = &sent.metadata { users::metadata(metadata)?; }
    let tx = at.client.transaction().await?;
    tx.execute("UPDATE auth.orgs SET name = coalesce($2, name), metadata = coalesce($3, metadata) WHERE id = $1", &[&at.access.org.id, &name, &sent.metadata]).await?;
    note(&tx, &at.access.org, &at.user, "updated", None, json!({"name": name, "metadata": sent.metadata.is_some()})).await?;
    let access = Access::find(&tx, &at.settings.orgs, Which::Id(at.access.org.id), &at.user.id).await?.ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(access.view()))
}
async fn delete(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<StatusCode> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:delete")).await?;
    svc.second_step(&ctx, &at.user)?;
    let tx = at.client.transaction().await?;
    hold(&tx, &at.settings, &at.access, &at.user).await?;
    tx.execute("DELETE FROM auth.orgs WHERE id = $1", &[&at.access.org.id]).await?;
    Events::emit(&tx, "auth.org.deleted", &json!({"org_id": at.access.org.id, "org": at.access.org.slug}), Some(&at.user.id), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)] struct Find { q: Option<String>, role: Option<String>, #[serde(flatten)] paging: Paging }
async fn members(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Query(find): Query<Find>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &slug, None).await?;
    members_of(&at.client, at.id(), None, &find).await.map(Json)
}
/// Text as it is, inside a LIKE.
pub fn like(text: &str) -> String { format!("%{}%", text.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_")) }
async fn members_of(client: &Object, org: i64, team: Option<&str>, find: &Find) -> Result<Value> {
    let (page, per_page) = find.paging.read();
    let q = find.q.as_deref().filter(|q| !q.is_empty()).map(like);
    let rows = client.query("SELECT u.id, u.email, u.name, m.role, u.avatar_url, ARRAY(SELECT t.team FROM auth.org_team_members t WHERE t.org_id = m.org_id AND t.user_id = u.id ORDER BY 1), m.joined_at, count(*) OVER ()
        FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id WHERE m.org_id = $1 AND ($2::text IS NULL OR u.email ILIKE $2 OR u.name ILIKE $2) AND ($3::text IS NULL OR m.role = $3)
          AND ($4::text IS NULL OR EXISTS (SELECT 1 FROM auth.org_team_members t WHERE t.org_id = m.org_id AND t.user_id = m.user_id AND t.team = $4))
        ORDER BY m.joined_at, u.id LIMIT $5 OFFSET $6", &[&org, &q, &find.role, &team, &per_page, &((page - 1) * per_page)]).await?;
    Ok(json!({"page": page, "per_page": per_page, "total": rows.first().map_or(0, |r| r.get::<_, i64>(7)), "data": rows.iter().map(|r| json!({"user_id": r.get::<_, String>(0), "email": r.get::<_, Option<String>>(1), "name": r.get::<_, String>(2),
        "role": r.get::<_, String>(3), "avatar_url": r.get::<_, Option<String>>(4), "teams": r.get::<_, Vec<String>>(5), "joined_at": r.get::<_, DateTime<Utc>>(6)})).collect::<Vec<_>>()}))
}
async fn role_held(client: &impl GenericClient, org: i64, user: &str) -> Result<String> { Ok(client.query_opt("SELECT role FROM auth.org_members WHERE org_id = $1 AND user_id = $2", &[&org, &user]).await?.ok_or_else(|| Error::not_found("There is no such member."))?.get(0)) }
/// Refuses leaving an organization without an owner. Hold it first.
async fn another_owner(client: &impl GenericClient, org: i64, user: &str) -> Result<()> {
    let left: bool = client.query_one("SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = $2 AND user_id <> $3)", &[&org, &OWNER, &user]).await?.get(0);
    if left { Ok(()) } else { Err(Error::conflict("This is the only owner: make someone else one first.").code("last_owner")) }
}
/// Whether someone may change a member with this role: nobody changes who may do more than they may.
fn may_change(access: &Access, settings: &config::Settings, roles: &[org_access::Role], held: &str) -> Result<()> {
    match roles.iter().find(|r| r.key == held) { Some(role) => access.may_give(&settings.orgs, role), None => Ok(()) }
}

#[derive(Deserialize)] struct Given { role: String }
async fn set_role(svc: Svc, ctx: Ctx, Path((slug, member)): Path<(String, String)>, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:members.manage")).await?;
    let roles = at.roles().await?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    let held = role_held(&tx, access.org.id, &member).await?;
    may_change(&access, &at.settings, &roles, &held)?;
    access.may_give(&at.settings.orgs, role(&roles, &sent.role)?)?;
    if held == OWNER && sent.role != OWNER { another_owner(&tx, access.org.id, &member).await?; }
    tx.execute("UPDATE auth.org_members SET role = $3 WHERE org_id = $1 AND user_id = $2", &[&access.org.id, &member, &sent.role]).await?;
    note(&tx, &access.org, &at.user, "member_changed", Some(&member), json!({"from": held, "to": sent.role})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"user_id": member, "role": sent.role})))
}
async fn remove_member(svc: Svc, ctx: Ctx, Path((slug, member)): Path<(String, String)>) -> Result<StatusCode> {
    // anyone may leave, whatever they may do here
    let leaving = ctx.user()?.id == member;
    let mut at = if leaving { Place::find(&svc, &ctx, &slug).await? } else { Place::enter(&svc, &ctx, &slug, Some("org:members.manage")).await? };
    let roles = at.roles().await?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    let held = role_held(&tx, access.org.id, &member).await?;
    if !leaving { may_change(&access, &at.settings, &roles, &held)?; }
    if held == OWNER { another_owner(&tx, access.org.id, &member).await?; }
    tx.execute("DELETE FROM auth.org_members WHERE org_id = $1 AND user_id = $2", &[&access.org.id, &member]).await?;
    tx.execute("UPDATE auth.sessions SET org_id = NULL WHERE user_id = $1 AND org_id = $2", &[&member, &access.org.id]).await?;
    note(&tx, &access.org, &at.user, if leaving { "member_left" } else { "member_removed" }, Some(&member), json!({"role": held})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
#[derive(Deserialize)] struct Transfer { user_id: String, keep_role: Option<String> }
async fn transfer(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Body(sent): Body<Transfer>) -> Result<Json<Value>> {
    let mut at = Place::enter(&svc, &ctx, &slug, None).await?;
    svc.second_step(&ctx, &at.user)?;
    if !at.access.is_owner() { return Err(Error::forbidden("Only an owner can do that.").code("org_permission_needed")); }
    if sent.user_id == at.user.id { return Err(unprocessable("Name another member.")); }
    let keep = sent.keep_role.unwrap_or_else(|| "admin".into());
    role(&at.roles().await?, &keep)?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    role_held(&tx, access.org.id, &sent.user_id).await?;
    tx.execute("UPDATE auth.org_members SET role = CASE WHEN user_id = $2 THEN $4 ELSE $5 END WHERE org_id = $1 AND user_id IN ($2, $3)", &[&access.org.id, &sent.user_id, &at.user.id, &OWNER, &keep]).await?;
    note(&tx, &access.org, &at.user, "transferred", Some(&sent.user_id), json!({"kept": keep})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"owner": sent.user_id, "your_role": keep})))
}

async fn roles(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &slug, None).await?;
    let counts: std::collections::HashMap<String, i64> = at.client.query("SELECT role, count(*) FROM auth.org_members WHERE org_id = $1 GROUP BY 1", &[&at.id()]).await?.iter().map(|r| (r.get(0), r.get(1))).collect();
    Ok(Json(json!({"data": at.roles().await?.iter().map(|r| { let mut view = r.view(); view["members"] = json!(counts.get(&r.key).unwrap_or(&0)); view }).collect::<Vec<_>>()})))
}
async fn permissions(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &slug, None).await?;
    Ok(Json(json!({"data": org_access::catalog(&at.settings.orgs).iter().map(|(key, description)| json!({"key": key, "description": description, "system": key.starts_with("org:")})).collect::<Vec<_>>()})))
}
#[derive(Deserialize)] struct Role { name: String, #[serde(default)] description: String, #[serde(default)] permissions: Vec<String> }
async fn save_role(svc: Svc, ctx: Ctx, Path((slug, key)): Path<(String, String)>, Body(sent): Body<Role>) -> Result<Json<Value>> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:roles.manage")).await?;
    let orgs = &at.settings.orgs;
    if !orgs.custom_roles { return Err(Error::forbidden("Organizations cannot make roles of their own here.").code("custom_roles_disabled")); }
    role_key(&key)?;
    if project_roles(orgs).iter().any(|r| r.key == key) { return Err(Error::conflict("Every organization has that role; it cannot be changed here.").code("role_not_editable")); }
    let new = org_access::Role { key: key.clone(), name: title(&sent.name)?, description: sent.description.chars().take(500).collect(), permissions: check_permissions(orgs, &sent.permissions)?, source: "organization" };
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    let here = roles_of(&tx, orgs, access.org.id).await?;
    access.may_give(orgs, &new)?;
    match here.iter().find(|r| r.key == key) {
        Some(old) => access.may_give(orgs, old)?,
        None => if here.iter().filter(|r| r.source == "organization").count() as i64 >= orgs.max_custom_roles { return Err(Error::conflict(format!("An organization has at most {} roles of its own.", orgs.max_custom_roles)).code("role_limit")); },
    }
    tx.execute("INSERT INTO auth.org_roles (org_id, key, name, description, permissions) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (org_id, key) DO UPDATE SET name = excluded.name, description = excluded.description, permissions = excluded.permissions",
        &[&access.org.id, &key, &new.name, &new.description, &new.permissions]).await?;
    note(&tx, &access.org, &at.user, "role_saved", Some(&key), json!({"permissions": new.permissions})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(new.view()))
}
async fn delete_role(svc: Svc, ctx: Ctx, Path((slug, key)): Path<(String, String)>) -> Result<StatusCode> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:roles.manage")).await?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    let here = roles_of(&tx, &at.settings.orgs, access.org.id).await?;
    let old = here.iter().find(|r| r.key == key && r.source == "organization").ok_or_else(|| Error::not_found("This organization has no such role of its own."))?;
    access.may_give(&at.settings.orgs, old)?;
    let used: bool = tx.query_one("SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = $2) OR EXISTS (SELECT 1 FROM auth.org_teams WHERE org_id = $1 AND role = $2)
        OR EXISTS (SELECT 1 FROM auth.org_invitations WHERE org_id = $1 AND role = $2 AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now())", &[&access.org.id, &key]).await?.get(0);
    if used { return Err(Error::conflict("Someone has this role, or is invited with it: give them another one first.").code("role_in_use")); }
    tx.execute("DELETE FROM auth.org_roles WHERE org_id = $1 AND key = $2", &[&access.org.id, &key]).await?;
    note(&tx, &access.org, &at.user, "role_deleted", Some(&key), json!({})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

async fn seat(client: &impl GenericClient, org: &Details) -> Result<()> {
    let Some(most) = org.max_members else { return Ok(()) };
    let taken: i64 = client.query_one("SELECT count(*) FROM auth.org_members WHERE org_id = $1", &[&org.id]).await?.get(0);
    if taken < i64::from(most) { Ok(()) } else { Err(Error::conflict("Every seat in this organization is taken.").code("seat_limit")) }
}
#[derive(Deserialize)] struct Invite { email: String, #[serde(default = "member")] role: String, redirect_to: Option<String> }
fn member() -> String { "member".into() }
async fn invite(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Body(sent): Body<Invite>) -> Result<(StatusCode, Json<Value>)> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let email = users::email(&sent.email)?;
    let redirect = at.settings.redirect(sent.redirect_to.as_deref())?;
    at.access.may_give(&at.settings.orgs, role(&at.roles().await?, &sent.role)?)?;
    svc.most("invite", &at.user.id, 50, Duration::from_secs(3600))?;
    not_too_many(&svc, &email)?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    seat(&tx, &access.org).await?;
    if tx.query_opt("SELECT 1 FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id WHERE m.org_id = $1 AND lower(u.email) = $2", &[&access.org.id, &email]).await?.is_some() { return Err(Error::conflict("They are a member already.").code("already_member")); }
    tx.execute("UPDATE auth.org_invitations SET revoked_at = now() WHERE org_id = $1 AND lower(email) = $2 AND accepted_at IS NULL AND revoked_at IS NULL", &[&access.org.id, &email]).await?;
    let row = tx.query_one("INSERT INTO auth.org_invitations (org_id, email, role, invited_by, expires_at) VALUES ($1, $2, $3, $4, now() + interval '7 days') RETURNING id, expires_at", &[&access.org.id, &email, &sent.role, &at.user.id]).await?;
    let id: i64 = row.get(0);
    svc.queue_mail(&tx, "invitation", &email, json!({"invitation": id, "redirect_to": redirect})).await?;
    note(&tx, &access.org, &at.user, "member_invited", Some(&email), json!({"role": sent.role})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    svc.app.jobs.wake();
    Ok((StatusCode::CREATED, Json(json!({"id": id, "email": email, "role": sent.role, "expires_at": row.get::<_, DateTime<Utc>>(1)}))))
}
async fn invitations(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Query(paging): Query<Paging>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let (page, per_page) = paging.read();
    let rows = at.client.query("SELECT id, email, role, expires_at, created_at, count(*) OVER () FROM auth.org_invitations WHERE org_id = $1 AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now() ORDER BY id DESC LIMIT $2 OFFSET $3", &[&at.id(), &per_page, &((page - 1) * per_page)]).await?;
    Ok(Json(json!({"page": page, "per_page": per_page, "total": rows.first().map_or(0, |r| r.get::<_, i64>(5)), "data": rows.iter().map(|r| json!({"id": r.get::<_, i64>(0), "email": r.get::<_, String>(1), "role": r.get::<_, String>(2), "expires_at": r.get::<_, DateTime<Utc>>(3), "created_at": r.get::<_, DateTime<Utc>>(4)})).collect::<Vec<_>>()})))
}
async fn revoke(svc: Svc, ctx: Ctx, Path((slug, id)): Path<(String, i64)>) -> Result<StatusCode> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:members.invite")).await?;
    let tx = at.client.transaction().await?;
    let row = tx.query_opt("UPDATE auth.org_invitations SET revoked_at = now() WHERE id = $1 AND org_id = $2 AND accepted_at IS NULL AND revoked_at IS NULL RETURNING email", &[&id, &at.access.org.id]).await?.ok_or_else(|| Error::not_found("There is no such invitation."))?;
    note(&tx, &at.access.org, &at.user, "invitation_revoked", Some(row.get(0)), json!({})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
#[derive(Deserialize)] struct Accept { token: String }
/// The token was in the mail, and the account has that mail's address: both have to be so.
async fn accept(svc: Svc, ctx: Ctx, Body(sent): Body<Accept>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    let settings = svc.settings().await?;
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt(&format!("SELECT {COLUMNS}, i.email, i.role FROM auth.org_invitations i JOIN auth.orgs o ON o.id = i.org_id WHERE i.hash = $1 AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now() FOR UPDATE OF o"), &[&sha256(&sent.token)]).await?.ok_or_else(spent)?;
    let (org, email, given): (_, String, String) = (Details::read(&row), row.get(9), row.get(10));
    if !user.email.as_deref().is_some_and(|mine| mine.eq_ignore_ascii_case(&email)) { return Err(Error::forbidden("This invitation is for another address. Sign in with the one it was sent to.").code("wrong_account")); }
    if org.suspended_at.is_some() { return Err(Error::conflict("This organization is suspended.").code("org_suspended")); }
    seat(&tx, &org).await?;
    if tx.execute("UPDATE auth.org_invitations SET accepted_at = now() WHERE hash = $1 AND accepted_at IS NULL AND revoked_at IS NULL", &[&sha256(&sent.token)]).await? == 0 { return Err(spent()); }
    // the role may be gone since
    let given = if roles_of(&tx, &settings.orgs, org.id).await?.iter().any(|r| r.key == given) { given } else { member() };
    if tx.execute("INSERT INTO auth.org_members (org_id, user_id, role) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", &[&org.id, &user.id, &given]).await? == 0 { return Err(Error::conflict("You are a member already.").code("already_member")); }
    note(&tx, &org, &user, "member_joined", Some(&user.id), json!({"role": given})).await?;
    let access = Access::find(&tx, &settings.orgs, Which::Id(org.id), &user.id).await?.ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(access.view()))
}

const TEAM: &str = "t.slug, t.name, t.description, t.role, (SELECT count(*) FROM auth.org_team_members m WHERE m.org_id = t.org_id AND m.team = t.slug), t.created_at";
fn team_view(r: &tokio_postgres::Row) -> Value { json!({"slug": r.get::<_, String>(0), "name": r.get::<_, String>(1), "description": r.get::<_, String>(2), "role": r.get::<_, Option<String>>(3), "members": r.get::<_, i64>(4), "created_at": r.get::<_, DateTime<Utc>>(5)}) }
fn no_team() -> Error { Error::not_found("There is no such team.") }
/// Its members get a team's role too, so giving it one, or putting someone in, is giving out what the role allows.
fn may_give_through(access: &Access, settings: &config::Settings, roles: &[org_access::Role], key: Option<&str>) -> Result<()> {
    let Some(key) = key else { return Ok(()) };
    if key == OWNER { return Err(unprocessable("A team cannot make its members owners.")); }
    access.may_give(&settings.orgs, role(roles, key)?)
}
async fn team_role(client: &impl GenericClient, org: i64, team: &str) -> Result<Option<String>> { Ok(client.query_opt("SELECT role FROM auth.org_teams WHERE org_id = $1 AND slug = $2", &[&org, &team]).await?.ok_or_else(no_team)?.get(0)) }

async fn teams(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &slug, None).await?;
    Ok(Json(json!({"data": at.client.query(&format!("SELECT {TEAM} FROM auth.org_teams t WHERE t.org_id = $1 ORDER BY t.name, t.slug"), &[&at.id()]).await?.iter().map(team_view).collect::<Vec<_>>()})))
}
#[derive(Deserialize)] struct NewTeam { slug: String, name: String, #[serde(default)] description: String, role: Option<String> }
async fn create_team(svc: Svc, ctx: Ctx, Path(org): Path<String>, Body(new): Body<NewTeam>) -> Result<(StatusCode, Json<Value>)> {
    let mut at = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    slug(&new.slug)?;
    let (name, description) = (title(&new.name)?, new.description.chars().take(500).collect::<String>());
    may_give_through(&at.access, &at.settings, &at.roles().await?, new.role.as_deref())?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    let there: i64 = tx.query_one("SELECT count(*) FROM auth.org_teams WHERE org_id = $1", &[&access.org.id]).await?.get(0);
    if there >= MOST_TEAMS { return Err(Error::conflict(format!("An organization has at most {MOST_TEAMS} teams.")).code("team_limit")); }
    let row = tx.query_opt("INSERT INTO auth.org_teams (org_id, slug, name, description, role) VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING RETURNING slug, name, description, role, 0::bigint, created_at", &[&access.org.id, &new.slug, &name, &description, &new.role]).await?
        .ok_or_else(|| Error::conflict("There is a team with that slug.").code("slug_taken"))?;
    note(&tx, &access.org, &at.user, "team_created", Some(&new.slug), json!({"role": new.role})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(team_view(&row))))
}
#[derive(Deserialize)] struct TeamChange { name: Option<String>, description: Option<String>, #[serde(default, deserialize_with = "sent")] role: Option<Option<String>> }
async fn update_team(svc: Svc, ctx: Ctx, Path((org, team)): Path<(String, String)>, Body(change): Body<TeamChange>) -> Result<Json<Value>> {
    let mut at = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let (name, description) = (change.name.as_deref().map(title).transpose()?, change.description.map(|d| d.chars().take(500).collect::<String>()));
    let roles = at.roles().await?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    if let Some(new) = &change.role {
        may_change(&access, &at.settings, &roles, team_role(&tx, access.org.id, &team).await?.as_deref().unwrap_or_default())?;
        may_give_through(&access, &at.settings, &roles, new.as_deref())?;
    }
    let row = tx.query_opt(&format!("UPDATE auth.org_teams t SET name = coalesce($3, name), description = coalesce($4, description), role = CASE WHEN $5 THEN $6 ELSE role END WHERE org_id = $1 AND slug = $2 RETURNING {TEAM}"),
        &[&access.org.id, &team, &name, &description, &change.role.is_some(), &change.role.clone().flatten()]).await?.ok_or_else(no_team)?;
    note(&tx, &access.org, &at.user, "team_changed", Some(&team), json!({"role": change.role})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(team_view(&row)))
}
async fn delete_team(svc: Svc, ctx: Ctx, Path((org, team)): Path<(String, String)>) -> Result<StatusCode> {
    let mut at = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let tx = at.client.transaction().await?;
    if tx.execute("DELETE FROM auth.org_teams WHERE org_id = $1 AND slug = $2", &[&at.access.org.id, &team]).await? == 0 { return Err(no_team()); }
    note(&tx, &at.access.org, &at.user, "team_deleted", Some(&team), json!({})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
async fn team_members(svc: Svc, ctx: Ctx, Path((org, team)): Path<(String, String)>, Query(find): Query<Find>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &org, None).await?;
    team_role(&at.client, at.id(), &team).await?;
    members_of(&at.client, at.id(), Some(&team), &find).await.map(Json)
}
async fn add_to_team(svc: Svc, ctx: Ctx, Path((org, team, member)): Path<(String, String, String)>) -> Result<StatusCode> {
    let mut at = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let roles = at.roles().await?;
    let tx = at.client.transaction().await?;
    let access = hold(&tx, &at.settings, &at.access, &at.user).await?;
    let through = team_role(&tx, access.org.id, &team).await?;
    // a role the project no longer has allows nothing
    may_give_through(&access, &at.settings, &roles, through.as_deref().filter(|key| roles.iter().any(|r| r.key == *key)))?;
    role_held(&tx, access.org.id, &member).await?;
    if tx.execute("INSERT INTO auth.org_team_members (org_id, team, user_id) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", &[&access.org.id, &team, &member]).await? == 1 { note(&tx, &access.org, &at.user, "team_member_added", Some(&member), json!({"team": team})).await?; }
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
async fn remove_from_team(svc: Svc, ctx: Ctx, Path((org, team, member)): Path<(String, String, String)>) -> Result<StatusCode> {
    let mut at = Place::enter(&svc, &ctx, &org, Some("org:teams.manage")).await?;
    let tx = at.client.transaction().await?;
    if tx.execute("DELETE FROM auth.org_team_members WHERE org_id = $1 AND team = $2 AND user_id = $3", &[&at.access.org.id, &team, &member]).await? == 0 { return Err(Error::not_found("They are not in that team.")); }
    note(&tx, &at.access.org, &at.user, "team_member_removed", Some(&member), json!({"team": team})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)] struct Security { require_mfa: bool }
async fn security(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Body(sent): Body<Security>) -> Result<Json<Value>> {
    let mut at = Place::enter(&svc, &ctx, &slug, Some("org:security.manage")).await?;
    // whoever turns it on without a second step of their own locks themselves out
    if sent.require_mfa && ctx.user()?.aal != "aal2" { return Err(Error::conflict("Sign in with your own second step first.").code("mfa_needed")); }
    let tx = at.client.transaction().await?;
    tx.execute("UPDATE auth.orgs SET require_mfa = $2 WHERE id = $1", &[&at.access.org.id, &sent.require_mfa]).await?;
    note(&tx, &at.access.org, &at.user, "security_changed", None, json!({"require_mfa": sent.require_mfa})).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"require_mfa": sent.require_mfa})))
}
#[derive(Deserialize)] struct Audit { limit: Option<i64>, before: Option<i64>, action: Option<String> }
async fn audit(svc: Svc, ctx: Ctx, Path(slug): Path<String>, Query(find): Query<Audit>) -> Result<Json<Value>> {
    let at = Place::enter(&svc, &ctx, &slug, Some(org_access::AUDIT.0)).await?;
    let limit = find.limit.unwrap_or(50).clamp(1, 200);
    let rows = at.client.query("SELECT id, action, actor, actor_email, target, data, created_at FROM auth.org_audit WHERE org_id = $1 AND id < $2 AND ($3::text IS NULL OR action = $3) ORDER BY id DESC LIMIT $4", &[&at.id(), &find.before.unwrap_or(i64::MAX), &find.action, &limit]).await?;
    let next = (rows.len() as i64 == limit).then(|| rows.last().map(|r| r.get::<_, i64>(0).to_string())).flatten();
    Ok(Json(json!({"next": next, "data": rows.iter().map(|r| json!({"id": r.get::<_, i64>(0).to_string(), "action": r.get::<_, String>(1), "actor": r.get::<_, Option<String>>(2), "actor_email": r.get::<_, Option<String>>(3),
        "target": r.get::<_, Option<String>>(4), "data": r.get::<_, Value>(5), "created_at": r.get::<_, DateTime<Utc>>(6)})).collect::<Vec<_>>()})))
}
