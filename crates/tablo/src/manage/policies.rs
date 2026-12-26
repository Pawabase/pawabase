use std::{collections::HashMap, sync::Arc};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use kernel::{Admin, App, Caller, Credential, Error, Org, Result, app::{Changed, audit}, caller::policy_context, catalog::Rule, policy::{Cond, Params, Policies, Where}};
use serde::Deserialize;
use serde_json::{Value, json};
use super::found;

const BUILT_IN: [&str; 4] = ["public", "authenticated", "owner", "service"];

/// Every place that names a policy: tables by our own list, buckets and channels by what other parts left in `pb.policy_uses`.
fn used_by(app: &App, elsewhere: &[(String, String)], name: &str) -> Vec<String> {
    let mut all: Vec<String> = Vec::new();
    for table in app.catalog().tables.values() { for (operation, rule) in &table.settings.operations { if let Rule::Policy(p) = rule && names(p, name) { all.push(format!("{}.{}", table.name, json!(operation).as_str().unwrap_or_default())); } } }
    all.extend(elsewhere.iter().filter(|(p, _)| p == name).map(|(_, place)| place.clone()));
    all.sort();
    all
}
/// Whether a condition names a policy, as itself or inside.
fn names(value: &Value, name: &str) -> bool { Cond::read(value).is_ok_and(|c| c.policies().contains(&name)) }

pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(query): Query<HashMap<String, String>>) -> Result<Json<Value>> {
    let q = query.get("q").map(|q| q.to_lowercase()).unwrap_or_default();
    let client = app.db().await?;
    let rows = client.query("SELECT name, condition, description, updated_at FROM pb.policies ORDER BY name", &[]).await?;
    let elsewhere = elsewhere(&app).await?;
    let conditions: Vec<(String, Value)> = rows.iter().map(|r| (r.get(0), r.get(1))).collect();
    let data: Vec<Value> = rows.iter().filter(|r| r.get::<_, String>(0).to_lowercase().contains(&q)).map(|r| {
        let name: String = r.get(0);
        let mut uses = used_by(&app, &elsewhere, &name);
        uses.extend(conditions.iter().filter(|(other, c)| *other != name && names(c, &name)).map(|(other, _)| format!("policy:{other}")));
        json!({"name": name, "condition": r.get::<_, Value>(1), "description": r.get::<_, String>(2), "updated_at": r.get::<_, chrono::DateTime<chrono::Utc>>(3), "used_by": uses})
    }).collect();
    Ok(Json(json!({"total": data.len(), "page": 1, "per_page": data.len(), "data": data})))
}
async fn elsewhere(app: &App) -> Result<Vec<(String, String)>> { Ok(app.db().await?.query("SELECT policy, place FROM pb.policy_uses", &[]).await?.iter().map(|r| (r.get(0), r.get(1))).collect()) }

#[derive(Deserialize)]
pub struct Body { name: Option<String>, condition: Option<Value>, description: Option<String> }
/// Reads a condition, and refuses one that names what is not there or itself.
fn check(app: &App, name: &str, condition: &Value) -> Result<()> {
    let cond = Cond::read(condition)?;
    let mut all: Policies = app.catalog().policies.clone();
    all.insert(name.to_owned(), cond);
    // every policy is followed to its end: one that is missing, or a circle, is an error here
    all[name].fields(&all)?;
    Ok(())
}
pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Json(body): Json<Body>) -> Result<(StatusCode, Json<Value>)> {
    let name = body.name.ok_or_else(|| Error::invalid("A policy needs a name."))?;
    let condition = body.condition.ok_or_else(|| Error::invalid("A policy needs a condition."))?;
    let fits = !name.is_empty() && name.len() <= 63 && name.chars().all(|c| c.is_ascii_alphanumeric() || "_-.:".contains(c)) && name.starts_with(|c: char| c.is_ascii_alphabetic());
    if !fits || BUILT_IN.contains(&name.as_str()) { return Err(Error::invalid(format!("\"{name}\" cannot be a policy's name."))); }
    check(&app, &name, &condition)?;
    let made = app.db().await?.execute("INSERT INTO pb.policies (name, condition, description) VALUES ($1, $2, $3) ON CONFLICT (name) DO NOTHING", &[&name, &condition, &body.description.clone().unwrap_or_default()]).await?;
    if made == 0 { return Err(Error::conflict(format!("There is a policy called \"{name}\" already.")).code("already_exists")); }
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "policy.created", &name, condition.clone()).await?;
    Ok((StatusCode::CREATED, Json(json!({"name": name, "condition": condition, "description": body.description.unwrap_or_default(), "used_by": []}))))
}
pub async fn change(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, Json(body): Json<Body>) -> Result<Json<Value>> {
    if body.name.as_ref().is_some_and(|n| *n != name) { return Err(Error::invalid("A policy keeps its name: tables, buckets and channels know it by that.")); }
    if let Some(condition) = &body.condition {
        check(&app, &name, condition)?;
        // the tables that use it must have the fields it looks at now
        let mut all = app.catalog().policies.clone();
        all.insert(name.clone(), Cond::read(condition)?);
        for table in app.catalog().tables.values() {
            for rule in table.settings.operations.values() {
                let Rule::Policy(p) = rule else { continue };
                if !names(p, &name) { continue; }
                for f in Cond::read(p)?.fields(&all)? { if table.column(&f).is_none() { return Err(Error::conflict(format!("{} uses this policy and has no field called \"{f}\".", table.name)).code("unknown_field")); } }
            }
        }
    }
    let row = app.db().await?.query_opt("UPDATE pb.policies SET condition = coalesce($2, condition), description = coalesce($3, description), updated_at = now() WHERE name = $1 RETURNING condition, description", &[&name, &body.condition, &body.description]).await?.ok_or_else(|| Error::not_found("There is no such policy."))?;
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "policy.changed", &name, row.get(0)).await?;
    Ok(Json(json!({"name": name, "condition": row.get::<_, Value>(0), "description": row.get::<_, String>(1), "used_by": used_by(&app, &elsewhere(&app).await?, &name)})))
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>) -> Result<StatusCode> {
    let mut uses = used_by(&app, &elsewhere(&app).await?, &name);
    uses.extend(app.catalog().policies.iter().filter(|(other, c)| **other != name && c.policies().contains(&name.as_str())).map(|(other, _)| format!("policy:{other}")));
    if !uses.is_empty() { return Err(Error::conflict(format!("It is used by {}.", uses.join(", "))).code("in_use").details(json!({"used_by": uses}))); }
    if app.db().await?.execute("DELETE FROM pb.policies WHERE name = $1", &[&name]).await? == 0 { return Err(Error::not_found("There is no such policy.")); }
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "policy.deleted", &name, json!({})).await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)]
pub struct Try { policy: Value, table: Option<String>, record: Option<Value>, #[serde(default)] input: Option<Value>, #[serde(default)] caller: Who }
#[derive(Default, Deserialize)]
#[serde(default)]
struct Who { authenticated: bool, user_id: Option<String>, email: Option<String>, roles: Vec<String>, permissions: Vec<String>, org_id: Option<String>, org_role: Option<String> }
/// What a policy says about someone made up, and the SQL it becomes.
pub async fn attempt(State(app): State<Arc<App>>, _: Admin, Json(body): Json<Try>) -> Result<Json<Value>> {
    let catalog = app.catalog();
    let cond = Cond::read(&body.policy)?;
    let caller = body.caller.authenticated.then(|| Caller { id: body.caller.user_id.unwrap_or_else(|| "example".into()), email: body.caller.email, roles: body.caller.roles, permissions: body.caller.permissions, kind: "user".into(), aal: "aal1".into(),
        org: body.caller.org_id.map(|id| Org { slug: id.clone(), id, role: body.caller.org_role.unwrap_or_else(|| "member".into()), permissions: vec![], teams: vec![] }), ..Default::default() });
    let mut ctx = policy_context(caller.as_ref(), &Credential::Publishable { id: "example".into() }, json!({"method": "GET", "path": "/", "ip": "203.0.113.7"}), &app.keys().values);
    if let Some(record) = &body.record { ctx["record"] = record.clone(); }
    if let Some(input) = &body.input { ctx["input"] = input.clone(); }
    let mut answer = json!({"allowed": cond.evaluate(&ctx, &catalog.policies)?});
    if let Some(table) = &body.table {
        let mut params = Params::default();
        if let Some(map) = ctx.as_object_mut() { map.remove("record"); }
        let sql = cond.to_sql(&ctx, &catalog.policies, found(&catalog, table)?, "t", &mut params)?;
        answer["sql"] = json!(match sql { Where::All => "true".to_owned(), Where::None => "false".to_owned(), Where::If(sql) => sql });
        answer["params"] = json!(params.0.iter().map(|p| match p { kernel::policy::Param::Text(t) => json!(t), kernel::policy::Param::List(l) => json!(l) }).collect::<Vec<_>>());
    }
    Ok(Json(answer))
}
