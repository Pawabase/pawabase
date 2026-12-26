//! Where the project's mail goes: a provider saved in Studio, or the server's own SMTP_URL. Without either it is written down and not sent.

use std::{sync::Arc, time::{Duration, Instant}};
use axum::{Json, extract::State, http::StatusCode};
use base64::Engine;
use kernel::{Admin, App, Error, Result, app::audit, post::Refusal};
use lettre::{AsyncSmtpTransport, AsyncTransport, Message, Tokio1Executor, message::{Attachment, Mailbox, MultiPart, SinglePart, header::ContentType}, transport::smtp::{authentication::Credentials, client::{Tls, TlsParameters}}};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use crate::{M, Mail, sendly::Sendly};

const HIDDEN: [&str; 3] = ["password", "api_key", "webhook_secret"];
/// Stands for a stored secret. Sent back, it keeps it.
const MASK: &str = "••••••••";
type Server = AsyncSmtpTransport<Tokio1Executor>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum From { Saved, Settings, Nowhere }
pub enum Way { Smtp(Server), Sendly(Sendly), None }
pub struct Provider { pub way: Way, pub from: From, sender: String, reply_to: Option<String>, paused: bool, /// As it was saved, references and all.
    saved: Map<String, Value>, pub webhook_secret: Option<String> }

/// What goes to one or more people.
#[derive(Clone, Debug, Default)]
pub struct Parcel { pub id: String, pub to: Vec<String>, pub subject: String, pub html: Option<String>, pub text: Option<String>, pub from: Option<String>, pub reply_to: Option<String>, pub cc: Vec<String>, pub bcc: Vec<String>, pub attachments: Vec<File> }
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct File { pub filename: String, #[serde(default)] pub content_type: String, #[serde(default)] pub size: usize, /// base64
    pub content: String }
/// It was taken: their id for it, what they said, and whether anybody was written to.
pub struct Taken { pub id: Option<String>, pub said: Value, pub sent: bool }

fn word<'a>(block: &'a Map<String, Value>, name: &str) -> Option<&'a str> { block.get(name).and_then(Value::as_str).map(str::trim).filter(|v| !v.is_empty()) }
/// The host, port and security of a mail server, as Studio writes them.
fn server(host: &str, port: u16, ssl: Option<bool>, tls: Option<bool>, login: Option<(String, String)>) -> std::result::Result<Server, String> {
    let ssl = ssl.unwrap_or(port == 465);
    let secure = || TlsParameters::new(host.to_owned()).map_err(|_| format!("{host} is not a host's name."));
    let tls = if ssl { Tls::Wrapper(secure()?) } else if tls.unwrap_or(port == 587) { Tls::Required(secure()?) } else { Tls::None };
    let mut made = Server::builder_dangerous(host).port(port).tls(tls).timeout(Some(Duration::from_secs(20)));
    if let Some((name, password)) = login { made = made.credentials(Credentials::new(name, password)); }
    Ok(made.build())
}
/// A mail server's own words, and what lies under them.
fn why(error: &lettre::transport::smtp::Error) -> String { let mut said = error.to_string(); let mut under = std::error::Error::source(error); while let Some(e) = under { let more = e.to_string(); if !said.contains(&more) { said += &format!(": {more}"); } under = e.source(); } said }

impl Provider {
    pub async fn load(app: &App) -> Result<Self> {
        let saved: Map<String, Value> = match app.db().await?.query_opt("SELECT sealed FROM mail.provider", &[]).await? { Some(row) => serde_json::from_slice(&app.seal.open("mail provider", row.get(0)).map_err(Error::internal)?).map_err(Error::internal)?, None => Map::new() };
        let mut block = saved.clone();
        for value in block.values_mut() { if let Some(name) = value.as_str().and_then(|v| v.strip_prefix("secret://")) { *value = app.secret(name).await?.map_or(Value::Null, Value::String); } }
        let sendly = word(&block, "kind") == Some("sendly");
        let (way, from) = if let Some(key) = word(&block, "api_key").filter(|_| sendly) { (Way::Sendly(Sendly { http: app.http.clone(), key: key.into() }), From::Saved) }
            else if let Some(host) = word(&block, "host").filter(|_| !sendly) {
                let port = block.get("port").and_then(Value::as_u64).and_then(|p| u16::try_from(p).ok()).unwrap_or(587);
                let login = word(&block, "username").zip(word(&block, "password")).map(|(a, b)| (a.to_owned(), b.to_owned()));
                match server(host, port, block.get("use_ssl").and_then(Value::as_bool), block.get("use_tls").and_then(Value::as_bool), login) { Ok(server) => (Way::Smtp(server), From::Saved), Err(error) => { tracing::error!(error, "the saved mail provider cannot be used"); (Way::None, From::Saved) } }
            }
            else if let Some(url) = &app.settings.smtp_url {
                // the address may hold a password, so what is wrong with it is not repeated
                (Way::Smtp(Server::from_url(url).map_err(|_| Error::internal("SMTP_URL is not an address like smtps://user:password@host"))?.timeout(Some(Duration::from_secs(20))).build()), From::Settings)
            } else { (Way::None, From::Nowhere) };
        let sender = word(&block, "from").map(str::to_owned).or_else(|| app.settings.mail_from.clone()).unwrap_or_default();
        if from == From::Settings && sender.is_empty() { return Err(Error::internal("MAIL_FROM is needed with SMTP_URL")); }
        Ok(Self { way, from, sender, reply_to: word(&block, "reply_to").map(str::to_owned), paused: block.get("suppress") == Some(&Value::Bool(true)), webhook_secret: word(&block, "webhook_secret").map(str::to_owned), saved })
    }
    pub fn ready(&self) -> bool { !self.paused && !matches!(self.way, Way::None) }
    fn shown(&self) -> Value {
        // some services take one token as both name and password
        let password = self.saved.get("password").cloned().unwrap_or_default();
        Value::Object(self.saved.iter().map(|(k, v)| { let hide = v.as_str().is_some_and(|t| !t.is_empty() && !t.starts_with("secret://")) && (HIDDEN.contains(&k.as_str()) || k == "username" && *v == password); (k.clone(), if hide { MASK.into() } else { v.clone() }) }).collect())
    }
    pub async fn deliver(&self, parcel: &Parcel) -> std::result::Result<Taken, Refusal> {
        if !self.ready() { return Ok(Taken { id: None, said: json!({"suppressed": true}), sent: false }); }
        let sender = parcel.from.clone().unwrap_or_else(|| self.sender.clone());
        let reply_to = parcel.reply_to.clone().or_else(|| self.reply_to.clone());
        match &self.way {
            Way::None => Ok(Taken { id: None, said: json!({"suppressed": true}), sent: false }),
            Way::Sendly(sendly) => sendly.send(parcel, &sender, reply_to.as_deref()).await,
            Way::Smtp(server) => {
                let (message, id) = write(parcel, &sender, reply_to.as_deref()).map_err(|e| (e, false))?;
                let answer = server.send(message).await.map_err(|e| (format!("The mail server did not take it: {}", why(&e)), !e.is_permanent()))?;
                Ok(Taken { id: Some(id), said: json!({"provider": "smtp", "code": answer.code().to_string(), "said": answer.message().collect::<Vec<_>>().join(" ").chars().take(300).collect::<String>()}), sent: true })
            }
        }
    }
}
fn write(p: &Parcel, sender: &str, reply_to: Option<&str>) -> std::result::Result<(Message, String), String> {
    let mailbox = |address: &str| address.trim().parse::<Mailbox>().map_err(|_| format!("\"{address}\" is not an email address."));
    let sender = mailbox(sender).map_err(|_| "There is no address to send from. Set the sender in Mail, under Delivery.".to_owned())?;
    let id = format!("<{}@{}>", p.id, sender.email.domain());
    let mut m = Message::builder().from(sender).message_id(Some(id.clone())).subject(p.subject.replace(['\r', '\n'], " "));
    for to in &p.to { m = m.to(mailbox(to)?); }
    for to in &p.cc { m = m.cc(mailbox(to)?); }
    for to in &p.bcc { m = m.bcc(mailbox(to)?); }
    if let Some(to) = reply_to { m = m.reply_to(mailbox(to)?); }
    let (text, html) = (p.text.clone().unwrap_or_default(), p.html.clone().filter(|h| !h.is_empty()));
    let failed = |_| "The mail could not be put together.".to_owned();
    let made = if p.attachments.is_empty() { match html { Some(html) => m.multipart(MultiPart::alternative_plain_html(text, html)), None => m.singlepart(SinglePart::plain(text)) } } else {
        let mut parts = match html { Some(html) => MultiPart::mixed().multipart(MultiPart::alternative_plain_html(text, html)), None => MultiPart::mixed().singlepart(SinglePart::plain(text)) };
        for file in &p.attachments {
            let bytes = base64::engine::general_purpose::STANDARD.decode(&file.content).map_err(|_| format!("The attachment \"{}\" is damaged.", file.filename))?;
            parts = parts.singlepart(Attachment::new(file.filename.clone()).body(bytes, ContentType::parse(&file.content_type).unwrap_or_else(|_| ContentType::parse("application/octet-stream").expect("a type"))));
        }
        m.multipart(parts)
    };
    Ok((made.map_err(failed)?, id))
}

impl Mail {
    pub async fn read_again(&self, app: &App) -> Result<()> { self.provider.store(Arc::new(Provider::load(app).await?)); Ok(()) }
}
pub async fn show(mail: M, _: Admin) -> Json<Value> { Json(json!({"provider": mail.provider.load().shown()})) }
#[derive(Deserialize, Serialize)] #[serde(rename_all = "lowercase")] enum Kind { Smtp, Sendly }
#[derive(Deserialize, Serialize)]
pub struct Block {
    #[serde(skip_serializing_if = "Option::is_none")] kind: Option<Kind>, #[serde(skip_serializing_if = "Option::is_none")] host: Option<String>, #[serde(skip_serializing_if = "Option::is_none")] port: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")] username: Option<String>, #[serde(skip_serializing_if = "Option::is_none")] password: Option<String>, #[serde(skip_serializing_if = "Option::is_none")] api_key: Option<String>, #[serde(skip_serializing_if = "Option::is_none")] webhook_secret: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")] from: Option<String>, #[serde(skip_serializing_if = "Option::is_none")] reply_to: Option<String>, #[serde(skip_serializing_if = "Option::is_none")] use_ssl: Option<bool>, #[serde(skip_serializing_if = "Option::is_none")] use_tls: Option<bool>, #[serde(skip_serializing_if = "Option::is_none")] suppress: Option<bool>,
}
pub async fn save(State(app): State<Arc<App>>, mail: M, ctx: Admin, Json(block): Json<Block>) -> Result<Json<Value>> {
    for address in [&block.from, &block.reply_to].into_iter().flatten().filter(|a| !a.trim().is_empty()) { if address.parse::<Mailbox>().is_err() { return Err(Error::invalid(format!("\"{address}\" is not an email address."))); } }
    let Value::Object(mut block) = serde_json::to_value(block).map_err(Error::internal)? else { return Err(Error::internal("a provider is an object")) };
    let old = mail.provider.load().saved.clone();
    // a stored password is only for the server it was given for
    let same = old.get("host") == block.get("host") && old.get("kind") == block.get("kind");
    for (name, value) in block.iter_mut() { if value == MASK { *value = if same { old.get(name).cloned().unwrap_or_default() } else { return Err(Error::invalid("Enter the password or key again: it was saved for another provider.")) }; } }
    for name in block.values().filter_map(|v| v.as_str()?.strip_prefix("secret://")) { if app.secret(name).await?.is_none() { return Err(Error::invalid(format!("There is no secret called {name}."))); } }
    let client = app.db().await?;
    if block.is_empty() { client.execute("DELETE FROM mail.provider", &[]).await?; } else {
        client.execute("INSERT INTO mail.provider (sealed) VALUES ($1) ON CONFLICT (one) DO UPDATE SET sealed = excluded.sealed, updated_at = now()", &[&app.seal.seal("mail provider", Value::Object(block).to_string().as_bytes())]).await?;
    }
    audit(&client, &ctx, "mail.provider.updated", "provider", json!({})).await?;
    drop(client);
    mail.read_again(&app).await?;
    app.tell("mail").await?;
    Ok(Json(json!({"provider": mail.provider.load().shown()})))
}
pub async fn remove(State(app): State<Arc<App>>, mail: M, ctx: Admin) -> Result<StatusCode> {
    app.db().await?.execute("DELETE FROM mail.provider", &[]).await?;
    audit(&app.db().await?, &ctx, "mail.provider.removed", "provider", json!({})).await?;
    mail.read_again(&app).await?;
    app.tell("mail").await?;
    Ok(StatusCode::NO_CONTENT)
}
/// What the project's mail is set to, and where each part of that comes from. Never a password: only whether there is one.
pub async fn config(State(app): State<Arc<App>>, mail: M, _: Admin) -> Json<Value> {
    let p = mail.provider.load();
    let saved = |name: &str| p.saved.get(name).cloned().unwrap_or(Value::Null);
    let source = match p.from { From::Saved => "saved", From::Settings => "deployment", From::Nowhere => "default" };
    let server = app.settings.smtp_url.as_deref().filter(|_| p.from == From::Settings).and_then(|u| reqwest::Url::parse(u).ok());
    let host = server.as_ref().map_or_else(|| saved("host"), |u| json!(u.host_str()));
    let port = server.as_ref().map_or_else(|| saved("port"), |u| json!(u.port()));
    let password = server.as_ref().map_or_else(|| !saved("password").is_null(), |u| u.password().is_some());
    let row = |setting: &str, value: Value, variable: &str| json!({"setting": setting, "value": value, "source": source, "variable": variable, "global_variable": variable});
    let sendly = match &p.way { Way::Sendly(s) => json!({"mode": s.mode(), "from": p.sender, "reply_to": p.reply_to, "source": "saved", "webhook": p.webhook_secret.is_some()}), _ => Value::Null };
    Json(json!({
        "configured": !matches!(p.way, Way::None), "provider": match &p.way { Way::Smtp(_) => "own", Way::Sendly(_) => "sendly", Way::None => "none" }, "transport": if sendly.is_null() { "smtp" } else { "sendly" }, "sendly": sendly, "suppressed": !p.ready(),
        "settings": [row("host", host, "SMTP_URL"), row("port", port, "SMTP_URL"), row("password", password.into(), "SMTP_URL"), row("from", p.sender.clone().into(), "MAIL_FROM"), row("reply_to", json!(p.reply_to), ""), row("suppress", p.paused.into(), "")],
        "source": match p.from { From::Saved => "saved", From::Settings => "variables", From::Nowhere => "none" }, "environment_prefix": "",
    }))
}
#[derive(Deserialize)]
pub struct Try { #[serde(default)] provider: String, #[serde(default)] host: String, port: Option<u16>, username: Option<String>, password: Option<String>, password_secret: Option<String>, api_key: Option<String>, api_key_secret: Option<String>, use_ssl: Option<bool>, use_tls: Option<bool> }
/// Signs in to a mail server, or asks Sendly about a key, without sending anything.
pub async fn connection(State(app): State<Arc<App>>, mail: M, _: Admin, Json(t): Json<Try>) -> Result<Json<Value>> {
    let saved = mail.provider.load().saved.clone();
    let real = async |value: Option<String>, name: Option<String>, kept: &str, may: bool| -> Result<Option<String>> {
        let given = value.filter(|v| !v.is_empty() && v != MASK).or(name.map(|n| format!("secret://{n}"))).or_else(|| word(&saved, kept).filter(|_| may).map(str::to_owned));
        match given { Some(v) => match v.strip_prefix("secret://") { Some(name) => app.secret(name).await, None => Ok(Some(v)) }, None => Ok(None) }
    };
    if t.provider == "sendly" { let key = real(t.api_key, t.api_key_secret, "api_key", true).await?.unwrap_or_default(); return Ok(Json(Sendly { http: app.http.clone(), key }.check().await)); }
    let host = t.host.trim().to_owned();
    if host.is_empty() { return Err(Error::invalid("Say the mail server's host.")); }
    // a saved password goes to the server it was saved for and nowhere else
    let same = word(&saved, "host") == Some(&host);
    let (name, password) = (real(t.username, None, "username", same).await?, real(t.password, t.password_secret, "password", same).await?);
    let port = t.port.unwrap_or(587);
    let mut steps = vec![format!("connected to {host}:{port}")];
    steps.push(match (&name, &password) { (Some(n), Some(p)) if n != p => format!("signed in as {n}"), (Some(_), Some(_)) => "signed in".into(), (Some(_), None) => "no password saved: sign-in not checked".into(), _ => "no sign-in needed".into() });
    let began = Instant::now();
    let login = name.zip(password);
    Ok(Json(match server(&host, port, t.use_ssl, t.use_tls, login) { Err(error) => json!({"ok": false, "error": error}), Ok(server) => match server.test_connection().await {
        Ok(true) => { steps.push(format!("took {} ms", began.elapsed().as_millis())); json!({"ok": true, "steps": steps}) }
        Ok(false) => json!({"ok": false, "error": "The server answered, but not as a mail server does."}),
        Err(error) => json!({"ok": false, "error": why(&error)}),
    } }))
}
