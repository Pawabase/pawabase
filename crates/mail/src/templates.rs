//! Templates: written in Studio, published as versions, filled in with a message's data.

use std::sync::Arc;
use axum::{Json, extract::{Path, State}, http::StatusCode};
use deadpool_postgres::GenericClient;
use kernel::{Admin, App, Ctx, Error, Result, app::audit};
use minijinja::{AutoEscape, Environment};
use serde::Deserialize;
use serde_json::{Value, json};

/// Steps one template may take: enough for a long list, not for a loop that never ends.
const FUEL: u64 = 400_000;
const LARGEST: usize = 512 << 10;

fn jinja() -> Environment<'static> {
    let mut env = Environment::new();
    env.set_fuel(Some(FUEL));
    // only HTML has something to escape; a subject says "&" as it is
    env.set_auto_escape_callback(|name| if name == "html" { AutoEscape::Html } else { AutoEscape::None });
    env.set_unknown_method_callback(minijinja_contrib::pycompat::unknown_method_callback);
    env
}
fn wrong(what: &str, error: &minijinja::Error) -> Error { Error::invalid(format!("{what}: {}{}", error.detail().map_or_else(|| error.kind().to_string(), str::to_owned), error.line().map(|l| format!(" (line {l})")).unwrap_or_default())) }
pub fn fill(subject: &str, html: Option<&str>, text: Option<&str>, data: &Value) -> Result<(String, Option<String>, Option<String>)> {
    let env = jinja();
    let one = |name: &str, source: &str| {
        let made = env.render_named_str(name, source, data).map_err(|e| wrong(&format!("The template's {name}"), &e))?;
        if made.len() > 4 << 20 { return Err(Error::invalid(format!("The template's {name} is too large."))); }
        Ok(made)
    };
    Ok((one("subject", subject)?, html.map(|h| one("html", h)).transpose()?, text.map(|t| one("text", t)).transpose()?))
}
pub async fn filled(app: &App, name: &str, data: &Value) -> Result<(String, Option<String>, Option<String>)> {
    let r = app.db().await?.query_opt("SELECT subject, html, \"text\", status FROM mail.templates WHERE name = $1", &[&name]).await?.ok_or_else(|| Error::not_found(format!("There is no mail template called \"{name}\".")))?;
    let (html, text): (String, String) = (r.get(1), r.get(2));
    if html.is_empty() && text.is_empty() { return Err(Error::conflict(format!("The mail template \"{name}\" is not published yet."))); }
    fill(r.get(0), Some(&html).filter(|h| !h.is_empty()).map(String::as_str), Some(&text).filter(|t| !t.is_empty()).map(String::as_str), data)
}
#[derive(Deserialize)] pub struct Preview { #[serde(default)] subject: String, #[serde(default)] html: String, #[serde(default)] text: String, #[serde(default)] data: Value }
pub async fn preview(_: Admin, Json(p): Json<Preview>) -> Result<Json<Value>> { let (subject, html, text) = fill(&p.subject, Some(&p.html), Some(&p.text), &p.data)?; Ok(Json(json!({"subject": subject, "html": html, "text": text}))) }

const ROW: &str = "to_jsonb(t)";
fn list_of() -> Value { json!([]) }
fn published() -> String { "published".into() }
#[derive(Deserialize)]
pub struct Body {
    name: String, #[serde(default)] description: String, #[serde(default)] subject: String, #[serde(default)] preheader: String, #[serde(default)] html: String, #[serde(default)] text: String, design: Option<Value>, draft: Option<Value>, #[serde(default = "published")] status: String,
    #[serde(default)] category: String, #[serde(default = "list_of")] tags: Value, #[serde(default)] folder: String, #[serde(default)] favorite: bool, #[serde(default = "list_of")] variables: Value,
}
fn name(name: &str) -> Result<()> { if name.len() <= 63 && name.starts_with(|c: char| c.is_ascii_lowercase()) && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-') { Ok(()) } else { Err(Error::invalid("A template's name is small letters, numbers, - and _, and starts with a letter.")) } }
impl Body {
    fn check(&self) -> Result<()> {
        name(&self.name)?;
        if !["draft", "published", "archived"].contains(&self.status.as_str()) { return Err(Error::invalid("A template is draft, published or archived.")); }
        let env = jinja();
        for (what, own) in [("subject", &self.subject), ("preheader", &self.preheader), ("html", &self.html), ("text", &self.text)] {
            let draft = self.draft.as_ref().and_then(|d| d[what].as_str()).unwrap_or_default();
            for (part, source) in [(what.to_owned(), own.as_str()), (format!("draft's {what}"), draft)] {
                if source.len() > LARGEST { return Err(Error::invalid(format!("The {part} is too large."))); }
                env.template_from_str(source).map_err(|e| wrong(&format!("The {part}"), &e))?;
            }
        }
        Ok(())
    }
}
fn gone(name: &str) -> Error { Error::not_found(format!("There is no mail template called \"{name}\".")) }
async fn find(client: &impl GenericClient, name: &str) -> Result<Value> { Ok(client.query_opt(&format!("SELECT {ROW} FROM mail.templates t WHERE name = $1"), &[&name]).await?.ok_or_else(|| gone(name))?.get(0)) }
async fn note(client: &impl GenericClient, ctx: &Ctx, what: &str, name: &str, more: Value) -> Result<()> { audit(client, ctx, &format!("mail-templates.{what}"), name, more).await }

pub async fn list(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> { Ok(Json(json!({"data": app.db().await?.query(&format!("SELECT {ROW} FROM mail.templates t ORDER BY name LIMIT 2000"), &[]).await?.iter().map(|r| r.get::<_, Value>(0)).collect::<Vec<_>>()}))) }
pub async fn one(State(app): State<Arc<App>>, _: Admin, Path(name): Path<String>) -> Result<Json<Value>> { Ok(Json(find(&app.db().await?, &name).await?)) }
pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Json(b): Json<Body>) -> Result<(StatusCode, Json<Value>)> {
    b.check()?;
    let client = app.db().await?;
    let made = client.query_opt(&format!("INSERT INTO mail.templates AS t (id, name, description, subject, preheader, html, \"text\", design, draft, status, category, tags, folder, favorite, variables) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15) ON CONFLICT (name) DO NOTHING RETURNING {ROW}"),
        &[&kernel::id(), &b.name, &b.description, &b.subject, &b.preheader, &b.html, &b.text, &b.design, &b.draft, &b.status, &b.category, &b.tags, &b.folder, &b.favorite, &b.variables]).await?.ok_or_else(|| Error::conflict(format!("There is a mail template called \"{}\" already.", b.name)).code("already_exists"))?;
    note(&client, &ctx, "created", &b.name, json!({})).await?;
    Ok((StatusCode::CREATED, Json(made.get(0))))
}
pub async fn replace(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, Json(b): Json<Body>) -> Result<Json<Value>> {
    b.check()?;
    let client = app.db().await?;
    if b.name != name { return Err(Error::invalid("Rename a template with its own action.")); }
    let made = client.query_opt(&format!("UPDATE mail.templates t SET description = $2, subject = $3, preheader = $4, html = $5, \"text\" = $6, design = $7, draft = $8, status = $9, category = $10, tags = $11, folder = $12, favorite = $13, variables = $14, updated_at = now() WHERE name = $1 RETURNING {ROW}"),
        &[&name, &b.description, &b.subject, &b.preheader, &b.html, &b.text, &b.design, &b.draft, &b.status, &b.category, &b.tags, &b.folder, &b.favorite, &b.variables]).await?.ok_or_else(|| gone(&name))?;
    note(&client, &ctx, "updated", &name, json!({})).await?;
    Ok(Json(made.get(0)))
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>) -> Result<StatusCode> {
    let client = app.db().await?;
    if client.execute("DELETE FROM mail.templates WHERE name = $1", &[&name]).await? == 0 { return Err(gone(&name)); }
    note(&client, &ctx, "deleted", &name, json!({})).await?;
    Ok(StatusCode::NO_CONTENT)
}
#[derive(Default, Deserialize)] pub struct Publish { #[serde(default)] note: String }
/// What waits in the draft becomes what is sent, and a version to come back to.
pub async fn publish(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, body: Option<Json<Publish>>) -> Result<Json<Value>> {
    let words: String = body.map(|b| b.0.note).unwrap_or_default().chars().take(255).collect();
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let mut made: Value = tx.query_opt(&format!("UPDATE mail.templates t SET subject = coalesce(draft->>'subject', subject), preheader = coalesce(draft->>'preheader', preheader), html = coalesce(draft->>'html', html), \"text\" = coalesce(draft->>'text', \"text\"),
        design = CASE WHEN draft ? 'design' THEN nullif(draft->'design', 'null') ELSE design END, draft = NULL, status = 'published', published_at = now(), updated_at = now() WHERE name = $1 RETURNING {ROW}"), &[&name]).await?.ok_or_else(|| gone(&name))?.get(0);
    if made["html"] == "" && made["text"] == "" { return Err(Error::invalid("A template needs a body before it can be published.")); }
    let number: i32 = tx.query_one("INSERT INTO mail.versions (id, template, number, subject, preheader, html, \"text\", design, note) SELECT $2, id, (SELECT coalesce(max(number), 0) + 1 FROM mail.versions v WHERE v.template = t.id), subject, preheader, html, \"text\", design, $3 FROM mail.templates t WHERE name = $1 RETURNING number", &[&name, &kernel::id(), &words]).await?.get(0);
    note(&tx, &ctx, "published", &name, json!({"version": number})).await?;
    tx.commit().await?;
    made["version"] = number.into();
    Ok(Json(made))
}
#[derive(Deserialize)] pub struct Rename { to: String }
pub async fn rename(State(app): State<Arc<App>>, ctx: Admin, Path(old): Path<String>, Json(body): Json<Rename>) -> Result<Json<Value>> {
    name(&body.to)?;
    let client = app.db().await?;
    if body.to == old { return Ok(Json(find(&client, &old).await?)); }
    if client.query_opt("SELECT 1 FROM mail.templates WHERE name = $1", &[&body.to]).await?.is_some() { return Err(Error::conflict(format!("There is a mail template called \"{}\" already.", body.to)).code("already_exists")); }
    let made = client.query_opt(&format!("UPDATE mail.templates t SET name = $2, updated_at = now() WHERE name = $1 RETURNING {ROW}"), &[&old, &body.to]).await?.ok_or_else(|| gone(&old))?;
    note(&client, &ctx, "renamed", &body.to, json!({"from": old})).await?;
    Ok(Json(made.get(0)))
}
pub async fn versions(State(app): State<Arc<App>>, _: Admin, Path(name): Path<String>) -> Result<Json<Value>> {
    let client = app.db().await?;
    find(&client, &name).await?;
    Ok(Json(json!({"data": client.query("SELECT to_jsonb(v) - 'design' || jsonb_build_object('template', t.name, 'has_design', v.design IS NOT NULL) FROM mail.versions v JOIN mail.templates t ON t.id = v.template WHERE t.name = $1 ORDER BY number DESC LIMIT 500", &[&name]).await?.iter().map(|r| r.get::<_, Value>(0)).collect::<Vec<_>>()})))
}
async fn old(client: &impl GenericClient, name: &str, number: i32) -> Result<Value> { Ok(client.query_opt("SELECT to_jsonb(v) || jsonb_build_object('template', t.name) FROM mail.versions v JOIN mail.templates t ON t.id = v.template WHERE t.name = $1 AND v.number = $2", &[&name, &number]).await?.ok_or_else(|| Error::not_found("There is no such version."))?.get(0)) }
pub async fn version(State(app): State<Arc<App>>, _: Admin, Path((name, number)): Path<(String, i32)>) -> Result<Json<Value>> { Ok(Json(old(&app.db().await?, &name, number).await?)) }
/// An older version becomes the draft; nothing that is sent changes until it is published.
pub async fn restore(State(app): State<Arc<App>>, ctx: Admin, Path((name, number)): Path<(String, i32)>) -> Result<Json<Value>> {
    let client = app.db().await?;
    let v = old(&client, &name, number).await?;
    let draft = json!({"subject": v["subject"], "preheader": v["preheader"], "html": v["html"], "text": v["text"], "design": v["design"], "saved_at": chrono::Utc::now(), "restored_from": number});
    let made = client.query_opt(&format!("UPDATE mail.templates t SET draft = $2, updated_at = now() WHERE name = $1 RETURNING {ROW}"), &[&name, &draft]).await?.ok_or_else(|| gone(&name))?;
    note(&client, &ctx, "restored", &name, json!({"version": number})).await?;
    Ok(Json(made.get(0)))
}
pub async fn usage(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> {
    let data: Value = app.db().await?.query_one("SELECT coalesce(jsonb_object_agg(t.name, jsonb_build_object('sent', m.sent, 'failed', m.failed, 'last_30_days', m.lately, 'last_sent_at', m.last)), '{}') FROM mail.templates t LEFT JOIN LATERAL
        (SELECT count(*) FILTER (WHERE status IN ('sent', 'delivered', 'suppressed')) AS sent, count(*) FILTER (WHERE status IN ('failed', 'bounced')) AS failed, count(*) FILTER (WHERE created_at >= now() - interval '30 days') AS lately, max(created_at) AS last FROM mail.messages WHERE template = t.name) m ON true", &[]).await?.get(0);
    Ok(Json(json!({"data": data})))
}
const KIT: &str = "to_jsonb(k) - 'one'";
fn nothing() -> Value { json!({}) }
#[derive(Deserialize)] pub struct Kit { #[serde(default = "nothing")] brand: Value, #[serde(default = "list_of")] palettes: Value, #[serde(default = "list_of")] blocks: Value, #[serde(default = "list_of")] folders: Value }
pub async fn kit(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> { Ok(Json(app.db().await?.query_opt(&format!("SELECT {KIT} FROM mail.kit k"), &[]).await?.map_or_else(|| json!({"brand": {}, "palettes": [], "blocks": [], "folders": []}), |r| r.get(0)))) }
pub async fn save_kit(State(app): State<Arc<App>>, ctx: Admin, Json(k): Json<Kit>) -> Result<Json<Value>> {
    let client = app.db().await?;
    let made = client.query_one(&format!("INSERT INTO mail.kit AS k (brand, palettes, blocks, folders) VALUES ($1, $2, $3, $4) ON CONFLICT (one) DO UPDATE SET brand = excluded.brand, palettes = excluded.palettes, blocks = excluded.blocks, folders = excluded.folders, updated_at = now() RETURNING {KIT}"), &[&k.brand, &k.palettes, &k.blocks, &k.folders]).await?;
    audit(&client, &ctx, "mail.kit.updated", "mail kit", json!({})).await?;
    Ok(Json(made.get(0)))
}
