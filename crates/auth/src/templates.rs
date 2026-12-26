//! What the emails say: ours, until an admin writes their own. `{{name}}` is replaced with what it stands for, and nothing else happens.

use std::collections::HashMap;
use deadpool_postgres::GenericClient;
use kernel::{Error, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use crate::service::unprocessable;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Template { pub subject: String, pub text: String, pub html: String }
struct Ours { name: &'static str, subject: &'static str, title: &'static str, words: &'static str, button: &'static str, after: &'static str, variables: &'static [&'static str] }

const LINK: &[&str] = &["link", "token", "email", "project", "minutes"];
const CODE: &[&str] = &["code", "email", "project", "minutes"];
const NOTICE: &[&str] = &["email", "project", "site"];
const OURS: [Ours; 11] = [
    Ours { name: "verify", subject: "Confirm your email address", title: "Confirm your email address", words: "Someone, we hope you, used {{email}} to make an account at {{project}}. Confirm that it is yours.", button: "Confirm", after: "The link works for a day. If you did not make an account, do not confirm it: nothing happens then.", variables: LINK },
    Ours { name: "account_exists", subject: "You already have an account", title: "You already have an account", words: "Someone, we hope you, tried to sign up at {{project}} with {{email}}, which already has an account. Sign in as you did before, or ask for a new password.", button: "", after: "If this was not you, there is nothing to do.", variables: NOTICE },
    Ours { name: "magic", subject: "Sign in to {{project}}", title: "Sign in to {{project}}", words: "Use this link to sign in as {{email}}.", button: "Sign in", after: "The link works once, for {{minutes}} minutes. If you did not ask for it, there is nothing to do.", variables: LINK },
    Ours { name: "email_code", subject: "{{code}} is your code for {{project}}", title: "Your sign-in code", words: "Enter this code to sign in to {{project}}:", button: "", after: "The code works once, for {{minutes}} minutes. Nobody from {{project}} will ever ask you for it.", variables: CODE },
    Ours { name: "mfa_code", subject: "{{code}} is your second step for {{project}}", title: "Your second step", words: "Enter this code to finish signing in to {{project}}:", button: "", after: "The code works once, for {{minutes}} minutes. If you are not signing in now, someone has your password: change it.", variables: CODE },
    Ours { name: "recovery", subject: "Choose a new password", title: "Choose a new password", words: "Someone, we hope you, asked for a new password for {{email}} at {{project}}.", button: "Choose a new password", after: "The link works once, for {{minutes}} minutes. If you did not ask for it, your password stays as it is.", variables: LINK },
    Ours { name: "email_change", subject: "Confirm your new email address", title: "Confirm your new email address", words: "Someone, we hope you, wants to use {{email}} for their account at {{project}} from now on.", button: "Confirm", after: "The link works for a day. If this was not you, do not confirm it.", variables: LINK },
    Ours { name: "email_changed", subject: "Your email address was changed", title: "Your email address was changed", words: "Your account at {{project}} uses another email address now, and no longer {{email}}.", button: "", after: "If this was not you, get in touch with {{project}} right away.", variables: NOTICE },
    Ours { name: "password_changed", subject: "Your password was changed", title: "Your password was changed", words: "The password of {{email}} at {{project}} was just changed.", button: "", after: "If this was not you, ask for a new password right away.", variables: NOTICE },
    Ours { name: "invitation", subject: "Join {{organization}} at {{project}}", title: "Join {{organization}}", words: "You are invited to join {{organization}} at {{project}} as {{role}}. Sign in as {{email}} to accept.", button: "See the invitation", after: "The invitation works for a week.", variables: &["link", "token", "email", "project", "organization", "role"] },
    Ours { name: "test", subject: "Email works", title: "Email works", words: "This is a test from {{project}}. Email is set up as it should be.", button: "", after: "", variables: NOTICE },
];
pub fn names() -> impl Iterator<Item = &'static str> { OURS.iter().map(|o| o.name) }

impl Ours {
    fn template(&self) -> Template {
        let (mut text, mut html) = (format!("{}\n", self.words), format!("<h1 style=\"font-size:20px;margin:0 0 12px\">{}</h1><p style=\"margin:0 0 20px\">{}</p>", self.title, self.words));
        if !self.button.is_empty() {
            text.push_str(&format!("\n{}: {{{{link}}}}\n", self.button));
            html.push_str(&format!("<p style=\"margin:0 0 20px\"><a href=\"{{{{link}}}}\" style=\"display:inline-block;padding:10px 18px;border-radius:8px;background:#18181b;color:#fff;text-decoration:none\">{}</a></p>", self.button));
        }
        if self.variables.contains(&"code") {
            text.push_str("\n{{code}}\n");
            html.push_str("<p style=\"margin:0 0 20px;font-size:28px;font-weight:600;letter-spacing:4px\">{{code}}</p>");
        }
        if !self.after.is_empty() { text.push_str(&format!("\n{}\n", self.after)); html.push_str(&format!("<p style=\"margin:0;color:#71717a;font-size:13px\">{}</p>", self.after)); }
        let html = format!("<!doctype html><html><body style=\"margin:0;padding:32px 16px;background:#fff;color:#18181b;font:15px/1.5 system-ui,sans-serif\"><div style=\"max-width:460px;margin:0 auto\">{html}</div></body></html>");
        Template { subject: self.subject.into(), text, html }
    }
}
fn ours(name: &str) -> Result<&'static Ours> { OURS.iter().find(|o| o.name == name).ok_or_else(|| Error::not_found("There is no email of that name.")) }

pub async fn load(client: &impl GenericClient, name: &str) -> Result<(Template, bool)> {
    let ours = ours(name)?;
    Ok(match client.query_opt("SELECT subject, text, html FROM auth.templates WHERE name = $1", &[&name]).await? { Some(r) => (Template { subject: r.get(0), text: r.get(1), html: r.get(2) }, true), None => (ours.template(), false) })
}
pub async fn view(client: &impl GenericClient, name: &str) -> Result<Value> {
    let (template, changed) = load(client, name).await?;
    Ok(json!({"name": name, "subject": template.subject, "text": template.text, "html": template.html, "changed": changed, "variables": ours(name)?.variables, "default": ours(name)?.template()}))
}
pub async fn save(client: &impl GenericClient, name: &str, template: &Template) -> Result<()> {
    let ours = ours(name)?;
    if template.subject.trim().is_empty() || template.subject.len() > 300 || template.subject.contains(['\r', '\n']) { return Err(unprocessable("The subject is one line of at most 300 characters.")); }
    if template.text.trim().is_empty() || template.text.len() > 50_000 || template.html.len() > 200_000 { return Err(unprocessable("An email needs its text, of at most 50 KB, and may have HTML of at most 200 KB.")); }
    for part in [&template.subject, &template.text, &template.html] {
        for name in used(part) { if !ours.variables.contains(&name) { return Err(unprocessable(format!("{{{{{name}}}}} means nothing in this email; it knows {}.", ours.variables.join(", ")))); } }
    }
    for needed in ["link", "code"] {
        if ours.variables.contains(&needed) && !used(&template.text).any(|n| n == needed || needed == "link" && n == "token") { return Err(unprocessable(format!("The text needs {{{{{needed}}}}}: without it the email leads nowhere."))); }
    }
    client.execute("INSERT INTO auth.templates (name, subject, text, html) VALUES ($1, $2, $3, $4) ON CONFLICT (name) DO UPDATE SET subject = excluded.subject, text = excluded.text, html = excluded.html, updated_at = now()", &[&name, &template.subject, &template.text, &template.html]).await?;
    Ok(())
}
pub async fn forget(client: &impl GenericClient, name: &str) -> Result<()> { ours(name)?; client.execute("DELETE FROM auth.templates WHERE name = $1", &[&name]).await?; Ok(()) }

fn used(text: &str) -> impl Iterator<Item = &str> { text.split("{{").skip(1).filter_map(|rest| rest.split_once("}}").map(|(name, _)| name.trim())) }
pub fn escape(text: &str) -> String { text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&#39;") }
fn fill(text: &str, values: &HashMap<&str, String>, html: bool) -> String {
    let mut out = String::with_capacity(text.len());
    let mut parts = text.split("{{");
    out.push_str(parts.next().unwrap_or_default());
    for part in parts {
        match part.split_once("}}") {
            Some((name, rest)) => { if let Some(value) = values.get(name.trim()) { if html { out.push_str(&escape(value)) } else { out.push_str(value) } } out.push_str(rest); }
            None => { out.push_str("{{"); out.push_str(part); }
        }
    }
    out
}
impl Template {
    pub fn fill(&self, values: &HashMap<&str, String>) -> Self {
        Self { subject: fill(&self.subject, values, false).replace(['\r', '\n'], " "), text: fill(&self.text, values, false), html: fill(&self.html, values, true) }
    }
}
