//! Sending email. Our own mails are written when they are sent: the queue only holds what they are about, never a link or a code.

use std::{collections::HashMap, sync::Arc, time::Duration};
use anyhow::Context;
use deadpool_postgres::GenericClient;
use kernel::{App, Error, Result, crypto::{sha256, word}, jobs::{Handler, Job, Jobs, NewJob, Outcome}, settings::Settings as Project};
use lettre::{AsyncSmtpTransport, AsyncTransport, Message, Tokio1Executor, message::{Mailbox, MultiPart}};
use serde_json::{Value, json};
use crate::{codes, config::Settings, service::{Auth, Svc}, templates, users::User};

const OURS: &str = "auth_mail";

pub struct Mail { server: Option<(AsyncSmtpTransport<Tokio1Executor>, Mailbox)>, /// Say in the log what would have been sent.
    development: bool }
pub struct Letter { pub subject: String, pub text: String, pub html: Option<String> }

impl Mail {
    pub fn new(settings: &Project) -> anyhow::Result<Self> {
        let server = match &settings.smtp_url {
            None => None,
            Some(url) => {
                // the address may hold a password, so what is wrong with it is not repeated
                let server = AsyncSmtpTransport::<Tokio1Executor>::from_url(url).map_err(|_| anyhow::anyhow!("SMTP_URL is not an address like smtps://user:password@host"))?.timeout(Some(Duration::from_secs(20))).build();
                Some((server, settings.mail_from.as_deref().context("MAIL_FROM is needed with SMTP_URL")?.parse().context("MAIL_FROM")?))
            }
        };
        Ok(Self { server, development: std::env::var("PAWABASE_ENV").is_ok_and(|v| v == "development") })
    }
    pub fn can_send(&self) -> bool { self.server.is_some() }
    /// Gives back whether it went out. An error says whether trying again may help.
    pub async fn send(&self, to: &str, letter: Letter) -> std::result::Result<bool, (String, bool)> {
        let Some((server, from)) = &self.server else {
            if self.development { tracing::info!(to, subject = letter.subject, text = letter.text, "no SMTP_URL is set; this mail would have been sent"); } else { tracing::warn!("a mail was not sent: no SMTP_URL is set"); }
            return Ok(false);
        };
        let to: Mailbox = to.parse().map_err(|_| ("The address is not one mail can go to.".to_owned(), false))?;
        let message = Message::builder().from(from.clone()).to(to).subject(letter.subject);
        let message = match letter.html.filter(|h| !h.is_empty()) { Some(html) => message.multipart(MultiPart::alternative_plain_html(letter.text, html)), None => message.body(letter.text) }.map_err(|_| ("The mail could not be put together.".to_owned(), false))?;
        server.send(message).await.map(|_| true).map_err(|e| (format!("The mail server did not take it: {}", e.status().map_or_else(|| "it could not be reached or did not answer".to_owned(), |code| code.to_string())), !e.is_permanent()))
    }
}
fn outcome(sent: std::result::Result<bool, (String, bool)>) -> Outcome {
    match sent { Ok(sent) => Outcome::done(Some(json!({"sent": sent}))), Err((error, again)) => Outcome { give_up: !again, ..Outcome::failed(error) } }
}

pub fn handle(app: &Arc<App>, auth: &Arc<Auth>) {
    app.jobs.handle("mail", Any(auth.clone()));
    app.jobs.handle(OURS, Ours(auth.clone()));
}
/// A mail another part wrote.
struct Any(Arc<Auth>);
#[async_trait::async_trait]
impl Handler for Any {
    async fn run(&self, _: &Arc<App>, job: &Job) -> Outcome {
        let text = |name: &str| job.payload.get(name).and_then(Value::as_str).map(str::to_owned);
        let (Some(subject), Some(body)) = (text("subject"), text("text").or_else(|| text("html"))) else { return Outcome { give_up: true, ..Outcome::failed("A mail needs a subject and a text.") } };
        outcome(self.0.mail.send(&job.target, Letter { subject: subject.replace(['\r', '\n'], " "), text: body, html: text("html") }).await)
    }
}
struct Ours(Arc<Auth>);
#[async_trait::async_trait]
impl Handler for Ours {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        let svc = Svc { app: app.clone(), auth: self.0.clone() };
        match svc.write(&job.target, &job.payload).await {
            Ok(Some(letter)) => outcome(svc.mail.send(&job.target, letter).await),
            Ok(None) => Outcome::done(None),
            Err(error) => Outcome::failed(error.message),
        }
    }
}

impl Svc {
    /// Queues one of our own mails. `about` says who and what for; whether there is anyone to write to is found out later, where nobody can time it.
    pub async fn queue_mail(&self, client: &impl GenericClient, what: &str, to: &str, about: Value) -> Result<()> {
        let mut payload = about;
        payload["what"] = json!(what);
        Jobs::enqueue(client, &NewJob { started_by: "auth".into(), ..NewJob::new(OURS, to, payload) }).await?;
        self.app.jobs.wake();
        Ok(())
    }
    fn link(&self, kind: &str, token: &str, redirect: Option<&str>) -> String {
        let mut query = url::form_urlencoded::Serializer::new(String::new());
        query.append_pair("token", token);
        if let Some(to) = redirect { query.append_pair("redirect_to", to); }
        format!("{}/auth/v1/links/{kind}?{}", self.app.settings.public_url, query.finish())
    }
    /// Writes one of our mails, or nothing when it is about someone who is not here.
    pub async fn write(&self, to: &str, about: &Value) -> Result<Option<Letter>> {
        let settings = self.settings().await?;
        let client = self.app.db().await?;
        let text = |name: &str| about.get(name).and_then(Value::as_str);
        let redirect = text("redirect_to");
        let mut values = HashMap::from([("email", to.to_owned()), ("project", settings.project_name.clone()), ("site", settings.site_url.clone())]);
        let what = text("what").unwrap_or_default();
        let mut template = what;
        let link = |values: &mut HashMap<&str, String>, purpose: &str, kind: &str, token: String| {
            values.insert("link", self.link(kind, &token, redirect));
            values.insert("minutes", (codes::lifetime(purpose) / 60).to_string());
            values.insert("token", token);
        };
        match what {
            // the sign-up waits in a code: the account is made when the address is confirmed
            "signup" => {
                template = "verify";
                let code = text("code").unwrap_or_default();
                if User::by_email(&client, to).await?.is_some() { client.execute("DELETE FROM auth.codes WHERE id = $1", &[&code]).await?; template = "account_exists"; }
                else {
                    let token = word(32);
                    if client.execute("UPDATE auth.codes SET hash = $2 WHERE id = $1 AND used_at IS NULL AND expires_at > now()", &[&code, &sha256(&token)]).await? == 0 { return Ok(None); }
                    link(&mut values, codes::SIGNUP, "verify", token);
                }
            }
            "verify" => match User::by_email(&client, to).await? {
                Some(user) if user.email_verified_at.is_none() && user.blocked_at.is_none() => link(&mut values, codes::VERIFY, "verify", codes::issue(&client, codes::VERIFY, Some(&user.id), Some(to), &codes::nothing()).await?),
                Some(_) => return Ok(None),
                None => {
                    let waiting = client.query("SELECT data, user_id FROM auth.codes WHERE email = $1 AND purpose = $2 AND used_at IS NULL AND expires_at > now() ORDER BY id DESC LIMIT 10", &[&to, &codes::SIGNUP]).await?;
                    let Some(latest) = waiting.first() else { return Ok(None) };
                    let (mut data, mut user): (Value, Option<String>) = (latest.get(0), latest.get(1));
                    // more than one sign-up waits, maybe not all by the same person: whoever confirms gets an account of their own and chooses a password then
                    if waiting.iter().any(|w| w.get::<_, Value>(0)["password"] != data["password"] || w.get::<_, Option<String>>(1) != user) { data = codes::nothing(); user = None; }
                    link(&mut values, codes::SIGNUP, "verify", codes::issue(&client, codes::SIGNUP, user.as_deref(), Some(to), &data).await?);
                }
            },
            "magic" | "email_code" => {
                let known = User::by_email(&client, to).await?;
                let welcome = match &known { Some(user) => user.blocked_at.is_none(), None => about["create"] == json!(true) && settings.signup_enabled && settings.email_refused(to).is_ok() };
                if !welcome { return Ok(None); }
                let data = json!({"create": known.is_none()});
                if what == "magic" { link(&mut values, codes::MAGIC, "magic", codes::issue(&client, codes::MAGIC, None, Some(to), &data).await?); }
                else { values.insert("code", self.new_digits(&client, codes::EMAIL_CODE, to, &data).await?); values.insert("minutes", (codes::lifetime(codes::EMAIL_CODE) / 60).to_string()); }
            }
            "recovery" => match User::by_email(&client, to).await?.filter(|u| u.blocked_at.is_none()) {
                Some(user) => link(&mut values, codes::RECOVERY, "recovery", codes::issue(&client, codes::RECOVERY, Some(&user.id), Some(to), &codes::nothing()).await?),
                None => return Ok(None),
            },
            "email_change" => {
                if User::by_email(&client, to).await?.is_some() { return Ok(None); }
                link(&mut values, codes::EMAIL_CHANGE, "email_change", codes::issue(&client, codes::EMAIL_CHANGE, text("user_id"), Some(to), &codes::nothing()).await?);
            }
            "mfa_code" => { values.insert("code", self.new_digits(&client, codes::MFA_EMAIL, text("user_id").unwrap_or_default(), &codes::nothing()).await?); values.insert("minutes", (codes::lifetime(codes::MFA_EMAIL) / 60).to_string()); }
            "invitation" => {
                let token = word(32);
                let sql = "UPDATE auth.org_invitations i SET hash = $2 FROM auth.orgs o WHERE i.id = $1 AND o.id = i.org_id AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now() RETURNING o.name, i.role";
                let Some(row) = client.query_opt(sql, &[&about["invitation"].as_i64().unwrap_or(0), &sha256(&token)]).await? else { return Ok(None) };
                values.insert("organization", row.get(0));
                values.insert("role", row.get(1));
                values.insert("link", match redirect { Some(to) => { let mut url = url::Url::parse(to).map_err(Error::internal)?; url.query_pairs_mut().append_pair("invitation_token", &token); url.into() } None => self.link("invite", &token, None) });
                values.insert("token", token);
            }
            _ => {}
        }
        let letter = templates::load(&client, template).await?.0.fill(&values);
        Ok(Some(Letter { subject: letter.subject, text: letter.text, html: Some(letter.html) }))
    }
}
/// The answer to everyone who asks for a mail, whoever they are.
pub fn on_its_way() -> Value { json!({"sent": true, "message": "If that address can be used here, a mail is on its way."}) }
/// So many mails to one address in an hour, whether or not it is someone's.
pub fn not_too_many(svc: &Svc, to: &str) -> Result<()> { svc.most("mail", to, 10, Duration::from_secs(3600)) }
/// Whether people have to confirm their address before they get in.
pub fn must_confirm(svc: &Svc, settings: &Settings) -> bool { settings.verification_required(svc) }
