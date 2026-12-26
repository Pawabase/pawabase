//! Sending email. Our own mails are written when they are sent: the queue only holds what they are about, never a link or a code.

use std::{collections::HashMap, sync::Arc, time::Duration};
use deadpool_postgres::GenericClient;
use kernel::{App, Error, Result, crypto::{sha256, word}, jobs::{Handler, Job, Jobs, NewJob, Outcome}};
use serde_json::{Value, json};
use crate::{codes, config::Settings, service::{Auth, Svc}, templates, users::User};

const OURS: &str = "auth_mail";

pub struct Letter { pub what: String, pub subject: String, pub text: String, pub html: String }
impl Letter { /// `key`: one letter, however often it is tried.
    pub fn sealed(self, key: &str) -> kernel::post::Letter { kernel::post::Letter { subject: self.subject, text: self.text, html: Some(self.html), key: key.into(), source: "auth", what: self.what } } }

pub fn handle(app: &Arc<App>, auth: &Arc<Auth>) { app.jobs.handle(OURS, Ours(auth.clone())); }
struct Ours(Arc<Auth>);
#[async_trait::async_trait]
impl Handler for Ours {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        let svc = Svc { app: app.clone(), auth: self.0.clone() };
        match svc.write(&job.target, &job.payload).await {
            Ok(Some(letter)) => match app.mail(&job.target, letter.sealed(&job.id)).await { Ok(sent) => Outcome::done(Some(json!({"sent": sent}))), Err((error, again)) => Outcome { give_up: !again, ..Outcome::failed(error) } },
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
        Ok(Some(Letter { what: template.into(), subject: letter.subject, text: letter.text, html: letter.html }))
    }
}
/// The answer to everyone who asks for a mail, whoever they are.
pub fn on_its_way() -> Value { json!({"sent": true, "message": "If that address can be used here, a mail is on its way."}) }
/// So many mails to one address in an hour, whether or not it is someone's.
pub fn not_too_many(svc: &Svc, to: &str) -> Result<()> { svc.most("mail", to, 10, Duration::from_secs(3600)) }
/// Whether people have to confirm their address before they get in.
pub fn must_confirm(svc: &Svc, settings: &Settings) -> bool { settings.verification_required(svc) }
