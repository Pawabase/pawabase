//! Writing, deploying and trying functions, and going back to an earlier version.

use std::{collections::BTreeMap, sync::Arc};
use axum::{Json, body::{Body, to_bytes}, extract::{Path, Query, State}, http::{Request, StatusCode}};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use deadpool_postgres::GenericClient;
use kernel::{Admin, App, Caller, Ctx, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use tower::ServiceExt;
use crate::{deploy::{Built, refused}, names, page::{Filters, Page}, run::{Given, run}, state::{Access, FUNCTIONS, LISTENING, missing, of}};

/// Versions kept of each function, to go back to.
const KEPT: i32 = 30;
const LARGEST_TRY: usize = 6 << 20;

const SHOWN: &str = "jsonb_build_object('name', f.name, 'description', f.description, 'access', f.access, 'admin', f.admin, 'sql', f.sql, 'timeout', f.timeout, 'version', f.version, 'packages', v.packages, 'size', length(v.code),
    'created_at', f.created_at, 'updated_at', f.updated_at)";
/// Midnight in UTC, for "today".
const TODAY: &str = "jsonb_build_object('runs_today', (SELECT count(*) FROM fn.calls c WHERE c.function = f.name AND c.at >= date_trunc('day', now())) + (SELECT count(*) FROM pb.jobs j WHERE j.kind = 'function' AND j.target = f.name AND j.created_at >= date_trunc('day', now())),
    'failed_today', (SELECT count(*) FROM fn.calls c WHERE c.function = f.name AND c.failed AND c.at >= date_trunc('day', now())) + (SELECT count(*) FROM pb.jobs j WHERE j.kind = 'function' AND j.target = f.name AND j.state = 'failed' AND j.created_at >= date_trunc('day', now())))";

#[derive(Deserialize)] pub struct Asked { q: Option<String> }
pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(page): Query<Page>, Query(asked): Query<Asked>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN lower(f.name || ' ' || f.description)) > 0", asked.q);
    Ok(Json(page.of(&app.db().await?, &format!("SELECT f.name, {SHOWN} || {TODAY} AS row FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = f.version WHERE {{}}"), "name", &filters).await?))
}
async fn shown(app: &App, name: &str) -> Result<Value> {
    let sql = format!("SELECT {SHOWN} || {TODAY} || jsonb_build_object('source', v.source) FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = f.version WHERE f.name = $1");
    Ok(app.db().await?.query_opt(&sql, &[&name]).await?.ok_or_else(|| missing(name))?.get(0))
}
pub async fn one(State(app): State<Arc<App>>, _: Admin, Path(name): Path<String>) -> Result<Json<Value>> { Ok(Json(shown(&app, &name).await?)) }

#[derive(Deserialize)]
pub struct Change {
    source: Option<String>, access: Option<Access>, admin: Option<bool>, sql: Option<bool>, timeout: Option<i32>, description: Option<String>,
    /// Versions to use in place of the ones it has: `{"zod": "3.23.8"}`, or `latest`.
    packages: Option<BTreeMap<String, String>>,
}
#[derive(Deserialize)] pub struct New { name: String, #[serde(flatten)] rest: Change }
impl Change {
    fn check(&self, app: &App) -> Result<()> {
        let most = app.settings.functions.time.as_secs() as i32;
        if self.timeout.is_some_and(|t| !(1..=most).contains(&t)) { return Err(Error::invalid(format!("A function may take 1 to {most} seconds.")).code("invalid_timeout")); }
        if self.description.as_ref().is_some_and(|d| d.len() > 2000) { return Err(Error::invalid("The description is too long.")); }
        if let Some(Access::Roles(roles)) = &self.access && (roles.is_empty() || roles.len() > 50 || roles.iter().any(|r| r.is_empty() || r.len() > 100)) { return Err(Error::invalid("Say which roles may call it: 1 to 50.").code("invalid_access")); }
        Ok(())
    }
    fn allows(&self) -> Value { json!({"access": self.access, "admin": self.admin, "sql": self.sql, "timeout": self.timeout}) }
}
/// Writes a version down and lets go of the oldest.
async fn deploy(client: &impl GenericClient, ctx: &Ctx, name: &str, version: i32, source: &str, built: &Built, note: &str) -> Result<()> {
    client.execute("INSERT INTO fn.versions (function, version, source, code, packages, lock, note, created_by) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        &[&name, &version, &source, &built.code, &json!(built.packages), &json!(built.lock), &note, &ctx.actor()]).await?;
    client.execute("DELETE FROM fn.versions WHERE function = $1 AND version <= $2", &[&name, &(version - KEPT)]).await?;
    Ok(())
}

pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Json(New { name, rest }): Json<New>) -> Result<(StatusCode, Json<Value>)> {
    names::name(&name)?;
    if name == "check" { return Err(Error::invalid("That name is ours.").code("invalid_name")); }
    rest.check(&app)?;
    let functions = of(&app)?;
    let source = rest.source.as_deref().ok_or_else(|| Error::invalid("Send the function's source."))?;
    let taken = || Error::conflict(format!("The name {name} is taken.")).code("already_exists");
    if app.db().await?.query_opt("SELECT 1 FROM fn.functions WHERE name = $1", &[&name]).await?.is_some() { return Err(taken()); }
    let built = functions.builder.build(source, &rest.packages.clone().unwrap_or_default(), &BTreeMap::new()).await.map_err(refused)?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let most = app.settings.functions.time.as_secs() as i32;
    let made = tx.execute("INSERT INTO fn.functions (name, description, access, admin, sql, timeout, version) VALUES ($1, $2, $3, $4, $5, $6, 1) ON CONFLICT DO NOTHING",
        &[&name, &rest.description.clone().unwrap_or_default(), &rest.access.as_ref().map_or(json!("key"), |a| json!(a)), &rest.admin.unwrap_or(false), &rest.sql.unwrap_or(false), &rest.timeout.unwrap_or(most)]).await?;
    if made == 0 { return Err(taken()); }
    deploy(&tx, &ctx, &name, 1, source, &built, "").await?;
    audit(&tx, &ctx, "function.created", &name, rest.allows()).await?;
    tx.commit().await?;
    functions.changed(&app, FUNCTIONS).await?;
    Ok((StatusCode::CREATED, Json(shown(&app, &name).await?)))
}
/// Deploys when there is new code or other package versions.
pub async fn change(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, Json(new): Json<Change>) -> Result<Json<Value>> {
    new.check(&app)?;
    let functions = of(&app)?;
    let mut built = None;
    if new.source.is_some() || new.packages.is_some() {
        let row = app.db().await?.query_opt("SELECT v.source, v.packages, v.lock FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = f.version WHERE f.name = $1", &[&name]).await?.ok_or_else(|| missing(&name))?;
        let source = new.source.clone().unwrap_or_else(|| row.get(0));
        let read = |i: usize| serde_json::from_value::<BTreeMap<String, String>>(row.get(i)).unwrap_or_default();
        let (mut pins, lock) = (read(1), read(2));
        pins.extend(new.packages.clone().unwrap_or_default());
        built = Some((functions.builder.build(&source, &pins, &lock).await.map_err(refused)?, source));
    }
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    // two deploys at once: one after the other
    let version: i32 = tx.query_opt("SELECT version FROM fn.functions WHERE name = $1 FOR UPDATE", &[&name]).await?.ok_or_else(|| missing(&name))?.get(0);
    if let Some((built, source)) = &built { deploy(&tx, &ctx, &name, version + 1, source, built, "").await?; }
    tx.execute("UPDATE fn.functions SET description = coalesce($2, description), access = coalesce($3, access), admin = coalesce($4, admin), sql = coalesce($5, sql), timeout = coalesce($6, timeout), version = $7, updated_at = now() WHERE name = $1",
        &[&name, &new.description, &new.access.as_ref().map(|a| json!(a)), &new.admin, &new.sql, &new.timeout, &(version + i32::from(built.is_some()))]).await?;
    audit(&tx, &ctx, if built.is_some() { "function.deployed" } else { "function.changed" }, &name, new.allows()).await?;
    tx.commit().await?;
    functions.changed(&app, FUNCTIONS).await?;
    Ok(Json(shown(&app, &name).await?))
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>) -> Result<StatusCode> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    if tx.execute("DELETE FROM fn.functions WHERE name = $1", &[&name]).await? == 0 { return Err(missing(&name)); }
    tx.execute("UPDATE pb.jobs SET state = 'cancelled', finished_at = now() WHERE kind = 'function' AND target = $1 AND state = 'waiting'", &[&name]).await?;
    tx.execute("UPDATE fn.sources SET function = NULL WHERE function = $1", &[&name]).await?;
    audit(&tx, &ctx, "function.deleted", &name, json!({})).await?;
    tx.commit().await?;
    let functions = of(&app)?;
    functions.changed(&app, FUNCTIONS).await?;
    functions.changed(&app, LISTENING).await?;
    Ok(StatusCode::NO_CONTENT)
}

pub async fn versions(State(app): State<Arc<App>>, _: Admin, Path(name): Path<String>, Query(page): Query<Page>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("f.name = $", Some(name));
    let row = "jsonb_build_object('version', v.version, 'created_at', v.created_at, 'created_by', v.created_by, 'size', length(v.code), 'packages', v.packages, 'note', v.note, 'live', v.version = f.version)";
    Ok(Json(page.of(&app.db().await?, &format!("SELECT v.version, {row} AS row FROM fn.versions v JOIN fn.functions f ON f.name = v.function WHERE {{}}"), "version DESC", &filters).await?))
}
pub async fn version(State(app): State<Arc<App>>, _: Admin, Path((name, version)): Path<(String, i32)>) -> Result<Json<Value>> {
    let sql = "SELECT jsonb_build_object('version', version, 'source', source, 'packages', packages, 'note', note, 'created_at', created_at, 'created_by', created_by) FROM fn.versions WHERE function = $1 AND version = $2";
    Ok(Json(app.db().await?.query_opt(sql, &[&name, &version]).await?.ok_or_else(|| gone(&name, version))?.get(0)))
}
fn gone(name: &str, version: i32) -> Error { Error::not_found(format!("Version {version} of {name} is not kept.")) }
/// Deploys an earlier version again, as the next one. It is not built again, so it is the very same code.
pub async fn restore(State(app): State<Arc<App>>, ctx: Admin, Path((name, version)): Path<(String, i32)>) -> Result<Json<Value>> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let now: i32 = tx.query_opt("SELECT version FROM fn.functions WHERE name = $1 FOR UPDATE", &[&name]).await?.ok_or_else(|| missing(&name))?.get(0);
    let made = tx.execute("INSERT INTO fn.versions (function, version, source, code, packages, lock, note, created_by) SELECT function, $3, source, code, packages, lock, $4, $5 FROM fn.versions WHERE function = $1 AND version = $2",
        &[&name, &version, &(now + 1), &format!("Back to version {version}"), &ctx.actor()]).await?;
    if made == 0 { return Err(gone(&name, version)); }
    tx.execute("UPDATE fn.functions SET version = $2, updated_at = now() WHERE name = $1", &[&name, &(now + 1)]).await?;
    audit(&tx, &ctx, "function.restored", &name, json!({"version": version})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, FUNCTIONS).await?;
    Ok(Json(shown(&app, &name).await?))
}

#[derive(Deserialize)] pub struct Source { source: String }
pub async fn check(State(app): State<Arc<App>>, _: Admin, Json(asked): Json<Source>) -> Result<Json<Value>> {
    Ok(Json(match of(&app)?.builder.build(&asked.source, &BTreeMap::new(), &BTreeMap::new()).await {
        Ok(built) => json!({"ok": true, "errors": [], "packages": built.packages.iter().map(|(name, version)| format!("{name}@{version}")).collect::<Vec<_>>(), "size": built.code.len()}),
        Err(problems) => json!({"ok": false, "errors": problems, "packages": [], "size": 0}),
    }))
}

#[derive(Deserialize)]
pub struct Try {
    /// Code to run in place of what is deployed.
    source: Option<String>,
    #[serde(default = "post")] method: String, #[serde(default)] path: String, #[serde(default)] headers: BTreeMap<String, String>, #[serde(default)] body: Value,
    /// Someone's id: the function is called as if they had.
    as_user: Option<String>,
}
fn post() -> String { "POST".into() }
/// Runs it once. It is a real run: what it changes stays changed.
pub async fn attempt(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, Json(asked): Json<Try>) -> Result<Json<Value>> {
    let functions = of(&app)?;
    let function = functions.find(&app, &name).await?;
    if !["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"].contains(&asked.method.as_str()) { return Err(Error::invalid("That is not a method.")); }
    let code = match &asked.source {
        Some(source) => {
            let row = app.db().await?.query_opt("SELECT packages, lock FROM fn.versions WHERE function = $1 AND version = $2", &[&name, &function.version]).await?.ok_or_else(|| missing(&name))?;
            let read = |i: usize| serde_json::from_value(row.get(i)).unwrap_or_default();
            Some(functions.builder.build(source, &read(0), &read(1)).await.map_err(refused)?.code)
        }
        None => None,
    };
    let caller = match asked.as_user.as_deref().filter(|id| !id.is_empty()) { Some(id) => Some(user(&app, &ctx, id).await?), None => None };
    let mut headers: Vec<(String, String)> = asked.headers.into_iter().map(|(name, value)| (name.to_lowercase(), value)).collect();
    let body = match asked.body { Value::Null => Vec::new(), Value::String(text) => text.into_bytes(), data => data.to_string().into_bytes() };
    if body.len() > LARGEST_TRY { return Err(Error::invalid("A function takes at most 6 MB.").code("too_large")); }
    if !body.is_empty() && !headers.iter().any(|(name, _)| name == "content-type") { headers.push(("content-type".into(), "application/json".into())); }
    let (path, query) = match asked.path.split_once('?') { Some((path, query)) => (path, Some(query.to_owned())), None => (asked.path.as_str(), None) };
    let path = if path.trim_matches('/').is_empty() { String::new() } else { format!("/{}", path.trim_start_matches('/')) };
    let given = Given { method: asked.method, headers, body: body.into(), path, query, caller, ip: ctx.ip.clone(), agent: ctx.agent.clone(), trigger: json!({"kind": "call"}), event: None, depth: 0, patient: true };
    let answer = run(&app, &functions, &function, code.as_deref(), given).await?;
    let headers: Map<String, Value> = answer.headers.iter().map(|(name, value)| (name.clone(), String::from_utf8_lossy(value).into())).collect();
    let (body, encoded) = match std::str::from_utf8(&answer.body) { Ok(text) => (text.to_owned(), false), Err(_) => (B64.encode(&answer.body), true) };
    Ok(Json(json!({"status": answer.status, "headers": headers, "body": body, "base64": encoded, "logs": answer.logs, "error": answer.error, "ms": answer.ms})))
}
/// Someone as their token would have them. `auth` knows; it is asked at its own address, inside.
async fn user(app: &Arc<App>, ctx: &Ctx, id: &str) -> Result<Caller> {
    let nobody = || Error::not_found("There is no such user.").code("no_user");
    if !id.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_')) { return Err(nobody()); }
    let router = app.router.get().cloned().ok_or_else(|| Error::unavailable("The project is still starting."))?;
    let path = format!("/auth/v1/manage/users/{id}");
    let mut request = Request::get(&path).body(Body::empty()).map_err(Error::internal)?;
    request.extensions_mut().insert(Ctx { method: "GET".into(), path, ..ctx.clone() });
    let answer = router.oneshot(request).await.unwrap_or_else(|never| match never {});
    if answer.status() != StatusCode::OK { return Err(nobody()); }
    let found: Value = serde_json::from_slice(&to_bytes(answer.into_body(), 1 << 20).await.map_err(Error::internal)?).map_err(Error::internal)?;
    let list = |name: &str| serde_json::from_value(found[name].clone()).unwrap_or_default();
    Ok(Caller { kind: "user".into(), id: found["id"].as_str().unwrap_or(id).into(), email: found["email"].as_str().map(Into::into), roles: list("roles"), permissions: list("permissions"), aal: "aal1".into(), ..Default::default() })
}
