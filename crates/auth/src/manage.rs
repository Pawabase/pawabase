//! `/auth/v1/manage`: what Studio and the project's own servers do. Every change is written down.

use std::sync::Arc;
use axum::{Json, Router, extract::{Path, Query}, http::StatusCode, routing::{delete, get, patch, post, put}};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::{Admin, App, Error, Result, app::audit, events::Events};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use crate::{codes, config, mfa, oauth, org_access::{COLUMNS, Details}, orgs::{like, title}, service::{Body, Paging, Svc, sent, unprocessable}, sessions, templates::{self, Template}, users::{self, New, SELECT, User}};

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/manage/users", get(list_users).post(create_user)).route("/auth/v1/manage/users/{id}", get(read_user).patch(change_user).delete(delete_user))
        .route("/auth/v1/manage/users/{id}/sign-out", post(sign_out)).route("/auth/v1/manage/users/{id}/sessions", get(user_sessions)).route("/auth/v1/manage/users/{id}/mfa", delete(remove_mfa))
        .route("/auth/v1/manage/roles", get(list_roles).post(create_role)).route("/auth/v1/manage/roles/{key}", patch(change_role).delete(delete_role))
        .route("/auth/v1/manage/settings", get(read_settings).patch(change_settings))
        .route("/auth/v1/manage/providers", get(list_providers)).route("/auth/v1/manage/providers/{name}", put(save_provider).delete(delete_provider))
        .route("/auth/v1/manage/history", get(history))
        .route("/auth/v1/manage/templates", get(list_templates)).route("/auth/v1/manage/templates/{name}", get(read_template).put(save_template).delete(reset_template)).route("/auth/v1/manage/email/test", post(test_email))
        .route("/auth/v1/manage/orgs", get(list_orgs)).route("/auth/v1/manage/orgs/{id}", get(read_org).patch(change_org).delete(delete_org))
}
fn listed(data: Vec<Value>, page: i64, per_page: i64, total: i64) -> Json<Value> { Json(json!({"data": data, "page": page, "per_page": per_page, "total": total})) }
fn nobody() -> Error { Error::not_found("There is no such person.") }

#[derive(Deserialize)] struct FindUsers { q: Option<String>, role: Option<String>, provider: Option<String>, blocked: Option<bool>, #[serde(flatten)] paging: Paging }
async fn list_users(svc: Svc, _: Admin, Query(find): Query<FindUsers>) -> Result<Json<Value>> {
    let (page, per_page) = find.paging.read();
    let q = find.q.as_deref().map(str::trim).filter(|q| !q.is_empty());
    let which = "WHERE ($1::text IS NULL OR u.email ILIKE $1 OR u.name ILIKE $1 OR u.username ILIKE $1 OR u.id = $2) AND ($3::text IS NULL OR EXISTS (SELECT 1 FROM auth.user_roles r WHERE r.user_id = u.id AND r.role = $3))
        AND ($4::text IS NULL OR EXISTS (SELECT 1 FROM auth.identities i WHERE i.user_id = u.id AND i.provider = $4)) AND ($5::bool IS NULL OR (u.blocked_at IS NOT NULL) = $5)";
    let (pattern, id) = (q.map(like), q.unwrap_or_default());
    let client = svc.app.db().await?;
    let total: i64 = client.query_one(&format!("SELECT count(*) FROM auth.users u {which}"), &[&pattern, &id, &find.role, &find.provider, &find.blocked]).await?.get(0);
    let rows = client.query(&format!("{SELECT} {which} ORDER BY u.created_at DESC, u.id LIMIT $6 OFFSET $7"), &[&pattern, &id, &find.role, &find.provider, &find.blocked, &per_page, &((page - 1) * per_page)]).await?;
    Ok(listed(rows.iter().map(|r| User::read(r).admin_view()).collect(), page, per_page, total))
}
#[derive(Deserialize)]
struct UserChange { email: Option<String>, password: Option<String>, username: Option<String>, name: Option<String>, avatar_url: Option<String>, roles: Option<Vec<String>>, app_metadata: Option<Value>, user_metadata: Option<Value>, blocked: Option<bool>, email_verified: Option<bool> }
impl UserChange {
    fn check(&self) -> Result<()> { for data in [&self.app_metadata, &self.user_metadata].into_iter().flatten() { users::metadata(data)?; } Ok(()) }
    async fn hash(&self, svc: &Svc, settings: &config::Settings, email: &str) -> Result<Option<String>> {
        let Some(password) = &self.password else { return Ok(None) };
        settings.password_policy.check(password, email)?;
        svc.passwords.hash(password).await.map(Some)
    }
}
async fn create_user(svc: Svc, ctx: Admin, Body(new): Body<UserChange>) -> Result<(StatusCode, Json<Value>)> {
    new.check()?;
    let settings = svc.settings().await?;
    let email = users::email(new.email.as_deref().unwrap_or_default())?;
    let hash = new.hash(&svc, &settings, &email).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    if let Some(roles) = &new.roles { users::roles_exist(&tx, roles).await?; }
    let user = users::create(&tx, &settings, New {
        email: Some(email.clone()), password_hash: hash, username: new.username.as_deref().map(users::username).transpose()?, name: users::name(new.name.as_deref().unwrap_or_default())?, avatar_url: new.avatar_url.as_deref().map(users::avatar).transpose()?.flatten(),
        user_metadata: new.user_metadata.unwrap_or_default(), app_metadata: new.app_metadata.unwrap_or_default(), verified: new.email_verified.unwrap_or(false), roles: new.roles, method: "admin".into(), ..Default::default()
    }, ctx.actor()).await.map_err(|e| if e.code == "email_taken" { Error::conflict("Someone has that address already.").code("email_taken") } else { e })?;
    if new.blocked == Some(true) { tx.execute("UPDATE auth.users SET blocked_at = now() WHERE id = $1", &[&user.id]).await?; }
    audit(&tx, &ctx, "user.created", &user.id, json!({"email": email})).await?;
    let user = User::by_id(&tx, &user.id).await?.ok_or_else(nobody)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(user.admin_view())))
}
async fn read_user(svc: Svc, _: Admin, Path(id): Path<String>) -> Result<Json<Value>> { Ok(Json(User::by_id(&svc.app.db().await?, &id).await?.ok_or_else(nobody)?.admin_view())) }
async fn change_user(svc: Svc, ctx: Admin, Path(id): Path<String>, Body(change): Body<UserChange>) -> Result<Json<Value>> {
    change.check()?;
    let settings = svc.settings().await?;
    let before = User::by_id(&svc.app.db().await?, &id).await?.ok_or_else(nobody)?;
    let email = change.email.as_deref().map(users::email).transpose()?.filter(|e| Some(e) != before.email.as_ref());
    if before.anonymous && (email.is_some() || change.password.is_some()) { return Err(Error::conflict("A guest makes a full account themselves.").code("anonymous")); }
    let hash = change.hash(&svc, &settings, email.as_deref().or(before.email.as_deref()).unwrap_or_default()).await?;
    let (name, username, avatar) = (change.name.as_deref().map(users::name).transpose()?, change.username.as_deref().map(users::username).transpose()?, change.avatar_url.as_deref().map(users::avatar).transpose()?);
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    // a new address is not confirmed because the old one was
    let verified = change.email_verified.or(email.is_some().then_some(false));
    let done = tx.execute("UPDATE auth.users SET email = coalesce($2, email), name = coalesce($3, name), username = coalesce($4, username), avatar_url = CASE WHEN $5 THEN $6 ELSE avatar_url END, app_metadata = coalesce($7, app_metadata), user_metadata = coalesce($8, user_metadata),
        password = coalesce($9, password), password_changed_at = CASE WHEN $9::text IS NOT NULL THEN now() ELSE password_changed_at END,
        email_verified_at = CASE $10::bool WHEN true THEN coalesce(CASE WHEN $2::text IS NULL THEN email_verified_at END, now()) WHEN false THEN NULL ELSE email_verified_at END,
        blocked_at = CASE $11::bool WHEN true THEN coalesce(blocked_at, now()) WHEN false THEN NULL ELSE blocked_at END, updated_at = now() WHERE id = $1",
        &[&id, &email, &name, &username, &avatar.is_some(), &avatar.flatten(), &change.app_metadata, &change.user_metadata, &hash, &verified, &change.blocked]).await
        .map_err(|e| if e.code().is_some_and(|c| c.code() == "23505") { Error::conflict("Someone has that address or username already.").code("already_exists") } else { e.into() })?;
    if done == 0 { return Err(nobody()); }
    if let Some(roles) = &change.roles { users::roles_exist(&tx, roles).await?; users::set_roles(&tx, &id, roles).await?; }
    if email.is_some() || hash.is_some() || change.blocked == Some(true) { codes::void(&tx, &id, before.email.as_deref()).await?; }
    let over = if hash.is_some() || change.blocked == Some(true) { sessions::end_all(&tx, &id).await? } else { Default::default() };
    let changed: Vec<&str> = [(email.is_some(), "email"), (hash.is_some(), "password"), (name.is_some(), "name"), (username.is_some(), "username"), (change.avatar_url.is_some(), "avatar_url"), (change.roles.is_some(), "roles"), (change.app_metadata.is_some(), "app_metadata"),
        (change.user_metadata.is_some(), "user_metadata"), (change.blocked.is_some(), "blocked"), (change.email_verified.is_some(), "email_verified")].into_iter().filter(|(yes, _)| *yes).map(|(_, what)| what).collect();
    audit(&tx, &ctx, "user.changed", &id, json!({"changed": changed, "roles": change.roles, "blocked": change.blocked})).await?;
    Events::emit(&tx, "auth.user.updated", &json!({"user_id": id, "changed": changed}), ctx.actor(), 0).await?;
    let user = User::by_id(&tx, &id).await?.ok_or_else(nobody)?;
    tx.commit().await?;
    drop(client);
    svc.ended(over).await?;
    if hash.is_some() && let Some(email) = &user.email { svc.forgive("password", email); }
    svc.app.events.wake();
    Ok(Json(user.admin_view()))
}
async fn delete_user(svc: Svc, ctx: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let over = sessions::end_all(&tx, &id).await?;
    let row = tx.query_opt("DELETE FROM auth.users WHERE id = $1 RETURNING email", &[&id]).await?.ok_or_else(nobody)?;
    let email: Option<String> = row.get(0);
    audit(&tx, &ctx, "user.deleted", &id, json!({"email": email})).await?;
    Events::emit(&tx, "auth.user.deleted", &json!({"user_id": id, "email": email}), ctx.actor(), 0).await?;
    tx.commit().await?;
    drop(client);
    svc.ended(over).await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
async fn known(client: &impl GenericClient, id: &str) -> Result<()> { client.query_opt("SELECT 1 FROM auth.users WHERE id = $1", &[&id]).await?.map(|_| ()).ok_or_else(nobody) }
async fn sign_out(svc: Svc, ctx: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    known(&client, &id).await?;
    let over = sessions::end_all(&client, &id).await?;
    let ended = over.sessions.len();
    audit(&client, &ctx, "user.signed_out", &id, json!({"sessions": ended})).await?;
    drop(client);
    svc.ended(over).await?;
    Ok(Json(json!({"ended": ended})))
}
async fn user_sessions(svc: Svc, _: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    known(&client, &id).await?;
    Ok(Json(json!({"data": sessions::list(&client, &id, None).await?})))
}
/// For someone who lost both their authenticator and their recovery codes.
async fn remove_mfa(svc: Svc, ctx: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    known(&tx, &id).await?;
    mfa::remove(&tx, &id).await?;
    audit(&tx, &ctx, "user.mfa_removed", &id, json!({})).await?;
    Events::emit(&tx, "auth.user.mfa_disabled", &json!({"user_id": id}), ctx.actor(), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

const ROLE: &str = "r.key, r.name, r.permissions, (SELECT count(*) FROM auth.user_roles u WHERE u.role = r.key), r.created_at";
fn role_view(r: &tokio_postgres::Row) -> Value { json!({"key": r.get::<_, String>(0), "name": r.get::<_, String>(1), "permissions": r.get::<_, Vec<String>>(2), "users": r.get::<_, i64>(3), "created_at": r.get::<_, DateTime<Utc>>(4)}) }
fn no_role() -> Error { Error::not_found("There is no such role.") }
fn check_role(key: &str, permissions: &[String]) -> Result<()> {
    if !(1..=63).contains(&key.len()) || !key.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b)) { return Err(unprocessable("A role's key is lowercase letters, digits, dashes and underscores.")); }
    if permissions.len() > 200 || permissions.iter().any(|p| p.is_empty() || p.len() > 100 || !p.bytes().all(|b| b.is_ascii_graphic())) { return Err(unprocessable("A role has at most 200 permissions, each a word like posts.write.")); }
    Ok(())
}
async fn list_roles(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let rows = svc.app.db().await?.query(&format!("SELECT {ROLE} FROM auth.roles r ORDER BY r.key LIMIT 1000"), &[]).await?;
    let total = rows.len() as i64;
    Ok(listed(rows.iter().map(role_view).collect(), 1, total, total))
}
#[derive(Deserialize)] struct NewRole { key: String, name: Option<String>, #[serde(default)] permissions: Vec<String> }
async fn create_role(svc: Svc, ctx: Admin, Body(new): Body<NewRole>) -> Result<(StatusCode, Json<Value>)> {
    check_role(&new.key, &new.permissions)?;
    let name = title(new.name.as_deref().unwrap_or(&new.key))?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt("INSERT INTO auth.roles (key, name, permissions) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING RETURNING key, name, permissions, 0::bigint, created_at", &[&new.key, &name, &new.permissions]).await?.ok_or_else(|| Error::conflict("There is a role with that key.").code("already_exists"))?;
    audit(&tx, &ctx, "role.created", &new.key, json!({"permissions": new.permissions})).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(role_view(&row))))
}
#[derive(Deserialize)] struct RoleChange { name: Option<String>, permissions: Option<Vec<String>> }
async fn change_role(svc: Svc, ctx: Admin, Path(key): Path<String>, Body(change): Body<RoleChange>) -> Result<Json<Value>> {
    if let Some(permissions) = &change.permissions { check_role(&key, permissions)?; }
    let name = change.name.as_deref().map(title).transpose()?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt(&format!("UPDATE auth.roles r SET name = coalesce($2, name), permissions = coalesce($3, permissions) WHERE key = $1 RETURNING {ROLE}"), &[&key, &name, &change.permissions]).await?.ok_or_else(no_role)?;
    audit(&tx, &ctx, "role.changed", &key, json!({"name": name, "permissions": change.permissions})).await?;
    tx.commit().await?;
    Ok(Json(role_view(&row)))
}
async fn delete_role(svc: Svc, ctx: Admin, Path(key): Path<String>) -> Result<StatusCode> {
    if svc.settings().await?.default_roles.contains(&key) { return Err(Error::conflict("New people get this role: change that in the settings first.").code("role_in_use")); }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    if tx.execute("DELETE FROM auth.roles WHERE key = $1", &[&key]).await? == 0 { return Err(no_role()); }
    audit(&tx, &ctx, "role.deleted", &key, json!({})).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

fn settings_view(svc: &Svc, settings: &config::Settings) -> Value {
    let mut view = json!(settings);
    // for Studio to say, not to set
    view["email_ready"] = json!(svc.app.can_mail());
    view["public_url"] = json!(svc.app.settings.public_url);
    view
}
async fn read_settings(svc: Svc, _: Admin) -> Result<Json<Value>> { Ok(Json(settings_view(&svc, &*svc.settings().await?))) }
async fn change_settings(svc: Svc, ctx: Admin, Body(mut change): Body<Value>) -> Result<Json<Value>> {
    if let Some(change) = change.as_object_mut() { change.remove("email_ready"); change.remove("public_url"); }
    let settings = svc.change_settings(&change).await?;
    audit(&svc.app.db().await?, &ctx, "auth_settings.changed", "", change).await?;
    Ok(Json(settings_view(&svc, &settings)))
}

fn provider_view(svc: &Svc, name: &str, row: Option<&tokio_postgres::Row>) -> Value {
    let mut view = json!({"name": name, "client_id": "", "has_secret": false, "enabled": false, "scopes": [], "configured": row.is_some(), "callback_url": oauth::callback(svc, name)});
    if let Some(r) = row {
        for (key, value) in [("client_id", json!(r.get::<_, String>(1))), ("has_secret", json!(r.get::<_, bool>(2))), ("enabled", json!(r.get::<_, bool>(3))), ("scopes", json!(r.get::<_, Vec<String>>(4)))] { view[key] = value; }
        if let Value::Object(options) = r.get::<_, Value>(5) { for (key, value) in options { view[key] = value; } }
    }
    view
}
const PROVIDER: &str = "name, client_id, sealed IS NOT NULL, enabled, scopes, options";
async fn list_providers(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let rows = svc.app.db().await?.query(&format!("SELECT {PROVIDER} FROM auth.providers ORDER BY name LIMIT 200"), &[]).await?;
    let find = |name: &str| rows.iter().find(|r| r.get::<_, String>(0) == name);
    let mut data: Vec<Value> = oauth::KNOWN.iter().map(|name| provider_view(&svc, name, find(name))).collect();
    data.extend(rows.iter().filter(|r| !oauth::KNOWN.contains(&r.get(0))).map(|r| provider_view(&svc, r.get(0), Some(r))));
    let total = data.len() as i64;
    Ok(listed(data, 1, total, total))
}
/// A secret that is not sent stays as it is: it is never shown, so nobody could send it back.
async fn save_provider(svc: Svc, ctx: Admin, Path(name): Path<String>, Body(said): Body<oauth::Said>) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let old = tx.query_opt(&format!("SELECT {PROVIDER}, sealed FROM auth.providers WHERE name = $1 FOR UPDATE"), &[&name]).await?;
    let mut options = match old.as_ref().map(|r| r.get::<_, Value>(5)) { Some(Value::Object(options)) => options, _ => Map::new() };
    let issuer = options.get("issuer").cloned();
    // what a list shows can be sent back as it is
    for (key, value) in said.options { if !matches!(key.as_str(), "name" | "has_secret" | "configured" | "callback_url") { if value.is_null() { options.remove(&key); } else { options.insert(key, value); } } }
    let secret = said.client_secret.filter(|s| !s.is_empty());
    let options = oauth::check(&svc, &name, Value::Object(options), secret.is_some() || old.as_ref().is_some_and(|r| r.get(2)))?;
    let client_id = said.client_id.map(|c| c.trim().to_owned()).or_else(|| old.as_ref().map(|r| r.get(1))).filter(|c| !c.is_empty() && c.len() <= 500).ok_or_else(|| unprocessable("client_id is needed."))?;
    // someone else's "person 42" is another person
    if issuer.is_some_and(|i| Some(i) != options.issuer.as_deref().map(|i| json!(i))) && tx.query_opt("SELECT 1 FROM auth.identities WHERE provider = $1 LIMIT 1", &[&name]).await?.is_some() {
        return Err(Error::conflict("People sign in with this provider already: add another one, with another name, for a new issuer.").code("provider_in_use"));
    }
    let scopes = said.scopes.or_else(|| old.as_ref().map(|r| r.get(4))).unwrap_or_default();
    if scopes.len() > 50 || scopes.iter().any(|s| s.is_empty() || s.len() > 200 || s.contains(char::is_whitespace)) { return Err(unprocessable("scopes is a list of words.")); }
    let sealed = secret.map(|s| svc.app.seal.seal(&format!("provider {name}"), s.as_bytes())).or_else(|| old.as_ref().and_then(|r| r.get(6)));
    let row = tx.query_one(&format!("INSERT INTO auth.providers (name, client_id, sealed, enabled, scopes, options) VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (name) DO UPDATE SET client_id = excluded.client_id, sealed = excluded.sealed, enabled = excluded.enabled, scopes = excluded.scopes, options = excluded.options, updated_at = now() RETURNING {PROVIDER}"),
        &[&name, &client_id, &sealed, &said.enabled.or_else(|| old.as_ref().map(|r| r.get(3))).unwrap_or(true), &scopes, &json!(options)]).await?;
    audit(&tx, &ctx, "provider.saved", &name, json!({"client_id": client_id, "enabled": row.get::<_, bool>(3), "options": options})).await?;
    tx.commit().await?;
    Ok(Json(provider_view(&svc, &name, Some(&row))))
}
async fn delete_provider(svc: Svc, ctx: Admin, Path(name): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    if tx.execute("DELETE FROM auth.providers WHERE name = $1", &[&name]).await? == 0 { return Err(Error::not_found("This project has no such provider.")); }
    audit(&tx, &ctx, "provider.deleted", &name, json!({})).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)] struct FindHistory { user: Option<String>, kind: Option<String>, success: Option<bool>, #[serde(flatten)] paging: Paging }
async fn history(svc: Svc, _: Admin, Query(find): Query<FindHistory>) -> Result<Json<Value>> {
    let (page, per_page) = find.paging.read();
    let which = "WHERE ($1::text IS NULL OR user_id = $1 OR lower(email) = lower($1)) AND ($2::text IS NULL OR kind = $2) AND ($3::bool IS NULL OR success = $3)";
    let client = svc.app.db().await?;
    let total: i64 = client.query_one(&format!("SELECT count(*) FROM auth.history {which}"), &[&find.user, &find.kind, &find.success]).await?.get(0);
    let rows = client.query(&format!("SELECT id, user_id, email, kind, method, success, reason, ip, user_agent, at FROM auth.history {which} ORDER BY id DESC LIMIT $4 OFFSET $5"), &[&find.user, &find.kind, &find.success, &per_page, &((page - 1) * per_page)]).await?;
    Ok(listed(rows.iter().map(|r| json!({"id": r.get::<_, i64>(0), "user_id": r.get::<_, Option<String>>(1), "email": r.get::<_, Option<String>>(2), "kind": r.get::<_, String>(3), "method": r.get::<_, String>(4), "success": r.get::<_, bool>(5),
        "reason": r.get::<_, Option<String>>(6), "ip": r.get::<_, Option<String>>(7), "user_agent": r.get::<_, Option<String>>(8), "at": r.get::<_, DateTime<Utc>>(9)})).collect(), page, per_page, total))
}

async fn list_templates(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let mut data = Vec::new();
    for name in templates::names() { data.push(templates::view(&client, name).await?); }
    let total = data.len() as i64;
    Ok(listed(data, 1, total, total))
}
async fn read_template(svc: Svc, _: Admin, Path(name): Path<String>) -> Result<Json<Value>> { templates::view(&svc.app.db().await?, &name).await.map(Json) }
async fn save_template(svc: Svc, ctx: Admin, Path(name): Path<String>, Body(template): Body<Template>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    templates::save(&client, &name, &template).await?;
    audit(&client, &ctx, "email_template.saved", &name, json!({"subject": template.subject})).await?;
    templates::view(&client, &name).await.map(Json)
}
async fn reset_template(svc: Svc, ctx: Admin, Path(name): Path<String>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    templates::forget(&client, &name).await?;
    audit(&client, &ctx, "email_template.reset", &name, json!({})).await?;
    templates::view(&client, &name).await.map(Json)
}
#[derive(Deserialize)] struct Test { to: String }
/// Sent right away, so whoever sets email up hears what is wrong with it.
async fn test_email(svc: Svc, ctx: Admin, Body(test): Body<Test>) -> Result<Json<Value>> {
    let to = users::email(&test.to)?;
    if !svc.app.can_mail() { return Err(Error::conflict("There is no mail provider yet. Set one up in Mail, under Delivery.").code("email_not_set_up")); }
    let letter = svc.write(&to, &json!({"what": "test"})).await?.ok_or_else(|| Error::internal("no test email"))?;
    svc.app.mail(&to, letter.sealed(&kernel::id())).await.map_err(|(error, _)| Error::new(StatusCode::BAD_GATEWAY, "email_failed", error))?;
    audit(&svc.app.db().await?, &ctx, "email.tested", &to, json!({})).await?;
    Ok(Json(json!({"sent": true})))
}

fn org_view(r: &tokio_postgres::Row) -> Value { let mut view = Details::read(r).view(); view["members"] = json!(r.get::<_, i64>(9)); view }
const MEMBERS: &str = "(SELECT count(*) FROM auth.org_members m WHERE m.org_id = o.id)";
fn no_org() -> Error { Error::not_found("There is no such organization.") }
#[derive(Deserialize)] struct FindOrgs { q: Option<String>, suspended: Option<bool>, #[serde(flatten)] paging: Paging }
async fn list_orgs(svc: Svc, _: Admin, Query(find): Query<FindOrgs>) -> Result<Json<Value>> {
    let (page, per_page) = find.paging.read();
    let q = find.q.as_deref().filter(|q| !q.is_empty()).map(like);
    let which = "WHERE ($1::text IS NULL OR o.slug ILIKE $1 OR o.name ILIKE $1) AND ($2::bool IS NULL OR (o.suspended_at IS NOT NULL) = $2)";
    let client = svc.app.db().await?;
    let total: i64 = client.query_one(&format!("SELECT count(*) FROM auth.orgs o {which}"), &[&q, &find.suspended]).await?.get(0);
    let rows = client.query(&format!("SELECT {COLUMNS}, {MEMBERS} FROM auth.orgs o {which} ORDER BY o.id DESC LIMIT $3 OFFSET $4"), &[&q, &find.suspended, &per_page, &((page - 1) * per_page)]).await?;
    Ok(listed(rows.iter().map(org_view).collect(), page, per_page, total))
}
async fn read_org(svc: Svc, _: Admin, Path(id): Path<i64>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let mut view = org_view(&client.query_opt(&format!("SELECT {COLUMNS}, {MEMBERS} FROM auth.orgs o WHERE o.id = $1"), &[&id]).await?.ok_or_else(no_org)?);
    view["people"] = json!(client.query("SELECT u.id, u.email, u.name, m.role, m.joined_at FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id WHERE m.org_id = $1 ORDER BY m.joined_at LIMIT 200", &[&id]).await?.iter()
        .map(|r| json!({"user_id": r.get::<_, String>(0), "email": r.get::<_, Option<String>>(1), "name": r.get::<_, String>(2), "role": r.get::<_, String>(3), "joined_at": r.get::<_, DateTime<Utc>>(4)})).collect::<Vec<_>>());
    Ok(Json(view))
}
#[derive(Deserialize)] struct OrgChange { name: Option<String>, metadata: Option<Value>, app_metadata: Option<Value>, #[serde(default, deserialize_with = "sent")] max_members: Option<Option<i32>>, suspended: Option<bool>, require_mfa: Option<bool> }
async fn change_org(svc: Svc, ctx: Admin, Path(id): Path<i64>, Body(change): Body<OrgChange>) -> Result<Json<Value>> {
    let name = change.name.as_deref().map(title).transpose()?;
    for data in [&change.metadata, &change.app_metadata].into_iter().flatten() { users::metadata(data)?; }
    if change.max_members.flatten().is_some_and(|m| m < 1) { return Err(unprocessable("max_members is at least 1, or null for no limit.")); }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt(&format!("UPDATE auth.orgs o SET name = coalesce($2, name), metadata = coalesce($3, metadata), app_metadata = coalesce($4, app_metadata), max_members = CASE WHEN $5 THEN $6 ELSE max_members END,
        suspended_at = CASE $7::bool WHEN true THEN coalesce(suspended_at, now()) WHEN false THEN NULL ELSE suspended_at END, require_mfa = coalesce($8, require_mfa) WHERE id = $1 RETURNING {COLUMNS}, {MEMBERS}"),
        &[&id, &name, &change.metadata, &change.app_metadata, &change.max_members.is_some(), &change.max_members.flatten(), &change.suspended, &change.require_mfa]).await?.ok_or_else(no_org)?;
    audit(&tx, &ctx, "org.changed", &id.to_string(), json!({"name": name, "max_members": change.max_members, "suspended": change.suspended, "require_mfa": change.require_mfa, "app_metadata": change.app_metadata.is_some()})).await?;
    tx.commit().await?;
    Ok(Json(org_view(&row)))
}
async fn delete_org(svc: Svc, ctx: Admin, Path(id): Path<i64>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let slug: String = tx.query_opt("DELETE FROM auth.orgs WHERE id = $1 RETURNING slug", &[&id]).await?.ok_or_else(no_org)?.get(0);
    audit(&tx, &ctx, "org.deleted", &id.to_string(), json!({"slug": slug})).await?;
    Events::emit(&tx, "auth.org.deleted", &json!({"org_id": id, "org": slug}), ctx.actor(), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
