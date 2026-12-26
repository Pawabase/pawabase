//! Messages: written down first, then sent now, by the queue, or when their time comes.

use std::{collections::HashMap, sync::Arc};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use base64::Engine;
use chrono::{DateTime, Utc};
use kernel::{Admin, App, Error, Result, app::audit, jobs::{Handler, Job, Jobs, NewJob, Outcome}, post::{Letter, Mailer, Refusal}};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{M, Mail, provider::{File, Parcel}, templates};

const TRIES: i32 = 3;
const MOST_FILES: usize = 10 << 20;
/// A message without what it carried; `{}` in the list of it.
const ROW: &str = "jsonb_build_object('id', id, 'to', \"to\", 'subject', subject, 'template', template, 'source', source, 'status', status, 'from_email', from_email, 'reply_to', reply_to, 'cc', cc, 'bcc', bcc, 'message_id', message_id, 'error', error, 'provider_response', provider_response, 'attempts', attempts, 'retry_of', retry_of,
    'scheduled_at', scheduled_at, 'sent_at', sent_at, 'created_at', created_at, 'updated_at', updated_at, 'attachments', (SELECT coalesce(jsonb_agg(a - 'content'), '[]') FROM jsonb_array_elements(coalesce(attachments, '[]')) a))";

#[derive(Deserialize)] #[serde(untagged)] enum To { One(String), Many(Vec<String>) }
#[derive(Deserialize)]
pub struct Body {
    to: To, #[serde(default)] cc: Vec<String>, #[serde(default)] bcc: Vec<String>, #[serde(default)] subject: Option<String>, html: Option<String>, text: Option<String>, template: Option<String>, #[serde(default)] data: Option<Value>,
    from_email: Option<String>, reply_to: Option<String>, #[serde(default)] attachments: Vec<File>, scheduled_at: Option<DateTime<Utc>>, source: Option<String>,
}
#[derive(Default)] struct Message { parcel: Parcel, template: Option<String>, source: String, data: Option<Value>, retry_of: Option<String> }
fn some(v: Option<String>) -> Option<String> { v.map(|v| v.trim().to_owned()).filter(|v| !v.is_empty()) }

/// A template is filled in here, so a message that waits goes out as it was when it was asked for.
async fn compose(app: &App, body: Body, source: &str) -> Result<Message> {
    let to: Vec<String> = match body.to { To::One(to) => vec![to], To::Many(all) => all }.into_iter().map(|t| t.trim().to_owned()).filter(|t| !t.is_empty()).collect();
    if to.is_empty() { return Err(Error::invalid("A message needs somebody to go to.")); }
    if to.len() + body.cc.len() + body.bcc.len() > 100 { return Err(Error::invalid("A message goes to 100 people at most.")); }
    for address in to.iter().chain(&body.cc).chain(&body.bcc).chain(&some(body.from_email.clone())).chain(&some(body.reply_to.clone())) { if address.parse::<lettre::message::Mailbox>().is_err() { return Err(Error::invalid(format!("\"{address}\" is not an email address."))); } }
    let (mut subject, mut html, mut text) = (body.subject.unwrap_or_default(), body.html.filter(|h| !h.is_empty()), body.text.filter(|t| !t.is_empty()));
    let template = some(body.template);
    if let Some(name) = &template {
        let (s, h, t) = templates::filled(app, name, body.data.as_ref().unwrap_or(&json!({}))).await?;
        if subject.is_empty() { subject = s; }
        html = html.or(h.filter(|h| !h.is_empty()));
        text = text.or(t.filter(|t| !t.is_empty()));
    }
    if html.is_none() && text.is_none() { return Err(Error::invalid("A message needs a text, HTML or a template.")); }
    let mut size = 0;
    let mut attachments = body.attachments;
    for file in &mut attachments {
        file.size = base64::engine::general_purpose::STANDARD.decode(&file.content).map_err(|_| Error::invalid(format!("The attachment \"{}\" is not base64.", file.filename)))?.len();
        if file.content_type.is_empty() { file.content_type = "application/octet-stream".into(); }
        size += file.size;
    }
    if size > MOST_FILES { return Err(Error::new(StatusCode::PAYLOAD_TOO_LARGE, "too_large", "Attachments can have 10 MB together.")); }
    Ok(Message { parcel: Parcel { id: kernel::id(), to, subject, html, text, from: some(body.from_email), reply_to: some(body.reply_to), cc: body.cc, bcc: body.bcc, attachments }, template, source: source.chars().take(32).collect(), data: body.data, retry_of: None })
}
async fn write_down(client: &impl deadpool_postgres::GenericClient, m: &Message, status: &str, at: Option<DateTime<Utc>>, contents: bool) -> Result<()> {
    let p = &m.parcel;
    let list = |l: &Vec<String>| (!l.is_empty()).then(|| l.clone());
    let (html, text) = if contents { (&p.html, &p.text) } else { (&None, &None) };
    let files = (!p.attachments.is_empty()).then(|| json!(p.attachments));
    client.execute("INSERT INTO mail.messages (id, \"to\", subject, template, source, status, from_email, reply_to, cc, bcc, html, \"text\", data, attachments, retry_of, scheduled_at, attempts) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, CASE WHEN $6 = 'sending' THEN 1 ELSE 0 END)
        ON CONFLICT (id) DO UPDATE SET status = 'sending', attempts = mail.messages.attempts + 1, updated_at = now()",
        &[&p.id, &p.to, &p.subject, &m.template, &m.source, &status, &p.from, &p.reply_to, &list(&p.cc), &list(&p.bcc), html, text, &m.data, &files, &m.retry_of, &at]).await?;
    Ok(())
}

impl Mail {
    /// Tries once, and writes down what came of it. `last`: nobody tries again.
    async fn attempt(&self, app: &App, parcel: &Parcel, last: bool) -> Result<std::result::Result<bool, Refusal>> {
        let began = std::time::Instant::now();
        let got = self.provider.load_full().deliver(parcel).await;
        kernel::trace::span("mail", "send", began, got.is_ok());
        let client = app.db().await?;
        Ok(match got {
            Ok(taken) => {
                client.execute("UPDATE mail.messages SET status = $2, message_id = $3, provider_response = $4, error = NULL, sent_at = CASE WHEN $2 = 'sent' THEN now() END, updated_at = now() WHERE id = $1", &[&parcel.id, &if taken.sent { "sent" } else { "suppressed" }, &taken.id, &taken.said]).await?;
                Ok(taken.sent)
            }
            Err((error, again)) => {
                let over = last || !again;
                client.execute("UPDATE mail.messages SET status = $2, error = $3, updated_at = now() WHERE id = $1", &[&parcel.id, &if over { "failed" } else { "queued" }, &error]).await?;
                if over { tracing::warn!(id = parcel.id, error, "an email was not sent"); }
                Err((error, again))
            }
        })
    }
}
/// What other parts send: tried again by whoever sends it, and kept without its words.
#[async_trait::async_trait]
impl Mailer for Mail {
    fn ready(&self) -> bool { self.provider.load().ready() }
    async fn send(&self, to: &str, letter: Letter) -> std::result::Result<bool, Refusal> {
        let failed = |e: Error| (e.message, true);
        let app = self.app.upgrade().ok_or_else(|| ("The server is stopping.".to_owned(), true))?;
        if !self.ready() && std::env::var("PAWABASE_ENV").is_ok_and(|v| v == "development") { tracing::info!(to, subject = letter.subject, text = letter.text, "there is no mail provider; this would have been sent"); }
        let message = Message { parcel: Parcel { id: letter.key, to: vec![to.to_owned()], subject: letter.subject, html: letter.html, text: Some(letter.text), ..Default::default() }, source: letter.source.into(), data: Some(json!({"what": letter.what})), ..Default::default() };
        // the subject of a code's email has the code in it
        let mut shown = Message { parcel: Parcel { html: None, text: None, ..message.parcel.clone() }, source: message.source.clone(), data: message.data.clone(), ..Default::default() };
        if letter.what.ends_with("code") { shown.parcel.subject = shown.parcel.subject.chars().map(|c| if c.is_ascii_digit() { '•' } else { c }).collect(); }
        write_down(&app.db().await.map_err(failed)?, &shown, "sending", None, false).await.map_err(failed)?;
        self.attempt(&app, &message.parcel, false).await.map_err(failed)?
    }
}
/// A message whose turn it is.
pub struct Queued(pub Arc<Mail>);
#[async_trait::async_trait]
impl Handler for Queued {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        let work = async {
            let client = app.db().await?;
            let id = match job.payload["message"].as_str() {
                Some(id) => id.to_owned(),
                // from another part: written down now
                None => {
                    let word = |name: &str| job.payload[name].as_str().map(str::to_owned);
                    let m = Message { parcel: Parcel { id: job.id.clone(), to: vec![job.target.clone()], subject: word("subject").unwrap_or_default(), html: word("html"), text: word("text"), ..Default::default() }, source: job.started_by.clone(), ..Default::default() };
                    if job.attempt == 1 { write_down(&client, &m, "queued", None, true).await?; }
                    job.id.clone()
                }
            };
            // cancelled meanwhile, or sent by a server that died before it could say so
            let Some(r) = client.query_opt("UPDATE mail.messages SET status = 'sending', attempts = attempts + 1, updated_at = now() WHERE id = $1 AND status IN ('queued', 'scheduled', 'sending') RETURNING \"to\", subject, html, \"text\", from_email, reply_to, coalesce(cc, '{}'), coalesce(bcc, '{}'), coalesce(attachments, '[]')", &[&id]).await? else { return Ok(Ok(false)) };
            drop(client);
            let parcel = Parcel { id, to: r.get(0), subject: r.get(1), html: r.get(2), text: r.get(3), from: r.get(4), reply_to: r.get(5), cc: r.get(6), bcc: r.get(7), attachments: serde_json::from_value(r.get(8)).map_err(Error::internal)? };
            self.0.attempt(app, &parcel, job.attempt >= job.max_attempts).await
        };
        let got: Result<std::result::Result<bool, Refusal>> = work.await;
        match got { Ok(Ok(sent)) => Outcome::done(Some(json!({"sent": sent}))), Ok(Err((error, again))) => Outcome { give_up: !again, ..Outcome::failed(error) }, Err(error) => Outcome::failed(error.message) }
    }
}
async fn queue(app: &App, m: &Message, at: Option<DateTime<Utc>>) -> Result<&'static str> {
    let at = at.filter(|at| *at > Utc::now());
    let status = if at.is_some() { "scheduled" } else { "queued" };
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    write_down(&tx, m, status, at, true).await?;
    Jobs::enqueue(&tx, &NewJob { due_at: at, max_attempts: TRIES, started_by: m.source.clone(), ..NewJob::new("mail", m.parcel.to[0].clone(), json!({"message": m.parcel.id})) }).await?;
    tx.commit().await?;
    app.jobs.wake();
    Ok(status)
}
/// For the project's servers: queued, and sent after this answers.
pub async fn send(State(app): State<Arc<App>>, _: Admin, Json(body): Json<Body>) -> Result<(StatusCode, Json<Value>)> {
    let (at, source) = (body.scheduled_at, body.source.clone().unwrap_or_else(|| "api".into()));
    let m = compose(&app, body, &source).await?;
    let status = queue(&app, &m, at).await?;
    Ok((StatusCode::CREATED, Json(json!({"id": m.parcel.id, "status": status}))))
}
/// For Studio, where someone waits to see how it went.
pub async fn now(State(app): State<Arc<App>>, mail: M, ctx: Admin, Json(mut body): Json<Body>) -> Result<Json<Value>> {
    let at = body.scheduled_at;
    if body.subject.is_none() && body.template.is_none() && body.text.is_none() && body.html.is_none() { body.subject = Some("A test from Pawabase".into()); body.text = Some("Email works. This was sent from Studio.".into()); }
    let m = compose(&app, body, if ctx.path.ends_with("/test") { "studio" } else { "composer" }).await?;
    if let Some(at) = at.filter(|at| *at > Utc::now()) { queue(&app, &m, Some(at)).await?; return Ok(Json(json!({"id": m.parcel.id, "scheduled": true, "scheduled_at": at, "to": m.parcel.to}))); }
    Ok(Json(at_once(&app, &mail, &m).await?))
}
async fn at_once(app: &App, mail: &Mail, m: &Message) -> Result<Value> {
    write_down(&app.db().await?, m, "sending", None, true).await?;
    match mail.attempt(app, &m.parcel, true).await? {
        Ok(sent) => Ok(json!({"id": m.parcel.id, "suppressed": !sent, "to": m.parcel.to})),
        Err((error, _)) => Err(Error::new(StatusCode::BAD_GATEWAY, "email_failed", error)),
    }
}

pub type Asked = Query<HashMap<String, String>>;
pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(q): Asked) -> Result<Json<Value>> {
    let word = |name: &str| q.get(name).map(|v| v.trim()).filter(|v| !v.is_empty());
    let n = |name: &str, or: i64, low: i64, high: i64| word(name).and_then(|v| v.parse::<i64>().ok()).unwrap_or(or).clamp(low, high);
    let (limit, offset) = (n("limit", 100, 1, 500), n("offset", 0, 0, 1_000_000));
    let statuses: Option<Vec<String>> = word("status").filter(|s| *s != "all").map(|s| s.split(',').map(str::to_owned).collect());
    let like = word("q").map(|q| format!("%{}%", q.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_")));
    let minutes = word("minutes").map(|_| n("minutes", 1440, 5, 90 * 1440) as i32);
    let mut rows: Vec<Value> = app.db().await?.query(&format!("SELECT {ROW} FROM mail.messages WHERE ($1::text[] IS NULL OR status = ANY($1)) AND ($2::text IS NULL OR template = $2) AND ($3::text IS NULL OR source = $3) AND ($4::int IS NULL OR created_at >= now() - make_interval(mins => $4))
        AND ($5::text IS NULL OR subject ILIKE $5 OR array_to_string(\"to\", ' ') ILIKE $5) ORDER BY id DESC LIMIT $6 OFFSET $7"), &[&statuses, &word("template"), &word("source"), &minutes, &like, &(limit + 1), &offset]).await?.iter().map(|r| r.get(0)).collect();
    let more = rows.len() as i64 > limit;
    rows.truncate(limit as usize);
    Ok(Json(json!({"data": rows, "more": more})))
}
fn gone() -> Error { Error::not_found("There is no such message.") }
pub async fn one(State(app): State<Arc<App>>, _: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let client = app.db().await?;
    let mut row: Value = client.query_opt(&format!("SELECT {ROW} || jsonb_build_object('html', html, 'text', \"text\", 'data', data) FROM mail.messages WHERE id = $1"), &[&id]).await?.ok_or_else(gone)?.get(0);
    row["retries"] = client.query(&format!("SELECT {ROW} FROM mail.messages WHERE retry_of = $1 ORDER BY id"), &[&id]).await?.iter().map(|r| r.get::<_, Value>(0)).collect();
    Ok(Json(row))
}
pub async fn again(State(app): State<Arc<App>>, mail: M, ctx: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let r = app.db().await?.query_opt("SELECT \"to\", subject, html, \"text\", from_email, reply_to, coalesce(cc, '{}'), coalesce(bcc, '{}'), coalesce(attachments, '[]'), template, source, data FROM mail.messages WHERE id = $1", &[&id]).await?.ok_or_else(gone)?;
    let m = Message { parcel: Parcel { id: kernel::id(), to: r.get(0), subject: r.get(1), html: r.get(2), text: r.get(3), from: r.get(4), reply_to: r.get(5), cc: r.get(6), bcc: r.get(7), attachments: serde_json::from_value(r.get(8)).map_err(Error::internal)? }, template: r.get(9), source: r.get(10), data: r.get(11), retry_of: Some(id.clone()) };
    if m.parcel.html.is_none() && m.parcel.text.is_none() { return Err(Error::conflict("What a sign-in email said is not kept, because it holds a link or a code. The person can ask for another one.")); }
    let mut sent = at_once(&app, &mail, &m).await?;
    audit(&app.db().await?, &ctx, "mail.sent_again", &id, json!({})).await?;
    sent["template"] = json!(m.template);
    Ok(Json(sent))
}
pub async fn cancel(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let client = app.db().await?;
    if client.execute("UPDATE mail.messages SET status = 'canceled', updated_at = now() WHERE id = $1 AND status IN ('scheduled', 'queued')", &[&id]).await? == 0 { return Err(Error::conflict("Only a message still waiting to be sent can be cancelled.")); }
    audit(&client, &ctx, "mail.cancelled", &id, json!({})).await?;
    Ok(Json(json!({"canceled": true})))
}
