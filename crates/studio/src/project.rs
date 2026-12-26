//! The project itself: its settings and how people sign in, API keys, secrets, what was asked of it and who changed what.

use std::collections::HashSet;
use chrono::{DateTime, Utc};
use kernel::{Error, Result, app::Changed, keys::{Gate, Keys}, scopes};
use serde_json::{Map, Value, json};
use crate::{Answer, Asked, S, asked, encode, later, nothing, number, people::MAILS, text};

const KEY: &str = "jsonb_build_object('id', id, 'name', name, 'role', kind, 'prefix', left(shown, 12), 'value', CASE WHEN kind = 'publishable' THEN shown END, 'key', CASE WHEN kind = 'publishable' THEN shown END, 'active', (revoked_at IS NULL OR revoked_at > now()) AND (expires_at IS NULL OR expires_at > now()),
    'scopes', scopes, 'allowed_ips', allowed_ips, 'allowed_routes', allowed_routes, 'expires_at', expires_at, 'revoked_at', revoked_at, 'last_used_at', last_used_at, 'use_count', use_count, 'created_by', created_by, 'created_at', created_at)";
const SECRET: &str = "jsonb_build_object('name', e.name, 'description', coalesce(s.description, ''), 'preview', '••••••••', 'updated_at', e.updated_at, 'updated_by', s.updated_by, 'version', coalesce(s.version, 1), 'rotated_at', coalesce(s.rotated_at, e.updated_at), 'age_days', extract(day FROM now() - coalesce(s.rotated_at, e.updated_at))::int,
    'rotate_every_days', s.rotate_every_days, 'due', coalesce(now() - s.rotated_at >= make_interval(days => s.rotate_every_days), false), 'has_previous', s.previous IS NOT NULL)";
const AUDIT: &str = "jsonb_build_object('id', id::text, 'actor', actor, 'action', action, 'target', target, 'details', details, 'ip', ip, 'created_at', at, 'updated_at', at)";
const REQUEST: &str = "jsonb_build_object('id', id::text, 'request_id', request, 'service', service, 'area', service, 'method', method, 'path', path, 'route', route, 'status', status, 'duration_ms', round(us / 1000.0, 2), 'started_at', at, 'created_at', at, 'role', role, 'user', coalesce(actor, user_id), 'ip', ip, 'country', country, 'user_agent', agent, 'error', error, 'notes', coalesce(notes, '{}'), 'bytes_in', bytes_in, 'bytes_out', bytes_out)";

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    Ok(match (method, p) {
        ("GET", ["settings"]) => settings(s).await?,
        ("PATCH", ["settings"]) => {
            if body["settings"].is_object() { change_settings(s, &body["settings"]).await?; }
            if body["auth"].is_object() { change_auth(s, &body["auth"]).await?; }
            settings(s).await?
        }
        ("GET", ["key-scopes"]) => scopes::catalog(),
        (_, ["keys", rest @ ..]) => return keys(s, method, rest, body).await,
        (_, ["secrets", rest @ ..]) => return secrets(s, method, rest, body).await,
        ("GET", ["audit"]) => json!({"data": audits(s, number(q, "limit", 100, 1, 500)).await?}),
        ("GET", ["requests"]) => {
            // `app`: what the app asked for, not what was done to the project
            let sql = format!("SELECT {REQUEST} FROM control.requests WHERE (NOT $1 OR service NOT IN ('project', 'other') AND path NOT LIKE '/%/v1/manage/%') ORDER BY id DESC LIMIT $2");
            json!({"data": s.rows(&sql, &[&(asked(q, "app") == Some("1")), &number(q, "limit", 50, 1, 200)]).await?})
        }
        ("GET", ["requests", id]) => s.row(&format!("SELECT {REQUEST} FROM control.requests WHERE request = $1 OR id::text = $1 LIMIT 1"), &[id]).await?.ok_or_else(|| Error::not_found("Nothing is kept about that request. It may be older than a week."))?,
        ("GET", ["advisor"]) => advice(s, number(q, "minutes", 60, 5, 1440)).await?,
        (_, ["api-docs", rest @ ..]) => docs(s, method, rest, body).await?,
        (_, ["status-page"]) => status_page(s, method, body).await?,
        ("GET", ["integrations"]) => json!({"data": []}),
        ("GET", ["imports"]) => json!({"imports": []}),
        ("GET", ["plan-usage"]) => json!({"plan": null, "usage": []}),
        (_, ["integrations", ..]) => return Err(later("Integrations")),
        (_, ["imports", ..]) => return Err(later("Importing from another service")),
        (_, ["code", ..]) => return Err(later("The project as code")),
        _ => return Err(nothing()),
    }.into())
}
pub async fn audits(s: &S, limit: i64) -> Result<Vec<Value>> { s.rows(&format!("SELECT {AUDIT} FROM pb.audit ORDER BY id DESC LIMIT $1"), &[&limit]).await }

// ---- settings

fn words(v: &Value) -> Vec<String> { v.as_array().map(|a| a.iter().filter_map(Value::as_str).map(|w| w.trim().to_owned()).filter(|w| !w.is_empty()).collect()).unwrap_or_default() }
async fn settings(s: &S) -> Result<Value> {
    let project = s.get("/control/v1/settings").await?;
    let mut settings = match s.app.setting("values").await? { Some(Value::Object(kept)) => kept, _ => Map::new() };
    if let Some(realtime) = s.app.setting("realtime").await? { settings.insert("realtime".into(), realtime); }
    if project["allowed_origins"].as_array().is_some_and(|o| !o.is_empty()) { settings.insert("cors_origins".into(), project["allowed_origins"].clone()); }
    if let Some(gate) = s.app.setting("gate").await? {
        if gate["ip_allowlist"].as_array().is_some_and(|a| !a.is_empty()) { settings.insert("ip_allowlist".into(), gate["ip_allowlist"].clone()); }
        if gate["maintenance"].is_object() { settings.insert("maintenance".into(), gate["maintenance"].clone()); }
    }
    Ok(json!({"id": "local", "project_name": project["name"], "settings": settings, "auth": auth(s).await?, "created_at": s.row("SELECT to_jsonb(min(created_at)) FROM pb.signing_keys", &[]).await.unwrap_or_default()}))
}
async fn change_settings(s: &S, change: &Value) -> Result<()> {
    let Some(change) = change.as_object() else { return Ok(()) };
    let mut values = match s.app.setting("values").await? { Some(Value::Object(kept)) => kept, _ => Map::new() };
    let mut gate: Gate = s.app.setting("gate").await?.and_then(|v| serde_json::from_value(v).ok()).unwrap_or_default();
    // everything is looked at before anything is written
    for (name, value) in change {
        match name.as_str() {
            "ip_allowlist" => {
                gate.ip_allowlist = words(value);
                if let Some(bad) = gate.ip_allowlist.iter().find(|ip| { let (base, size) = ip.split_once('/').map_or((ip.as_str(), None), |(b, s)| (b, Some(s))); base.parse::<std::net::IpAddr>().is_err() || size.is_some_and(|s| s.parse::<u8>().map_or(true, |s| s > 128)) }) { return Err(Error::invalid(format!("\"{bad}\" is not an address or a range, such as 203.0.113.0/24."))); }
            }
            "maintenance" => gate.maintenance = if value.is_null() { Default::default() } else { serde_json::from_value(value.clone()).map_err(|e| Error::invalid(format!("Those maintenance settings cannot be used: {e}.")))? },
            "realtime" => if !value.is_null() { realtime::check_defaults(&s.app, value)?; },
            "cors_origins" => {}
            _ => { if name.is_empty() || name.len() > 100 { return Err(Error::invalid("A value needs a name of up to 100 letters.")); } if value.is_null() { values.remove(name); } else { values.insert(name.clone(), value.clone()); } }
        }
    }
    if serde_json::to_string(&values).map_or(0, |v| v.len()) > 256 << 10 { return Err(Error::invalid("The plain values can have 256 KB together.")); }
    if let Some(origins) = change.get("cors_origins") { s.ask("PATCH", "/control/v1/settings", Some(json!({"allowed_origins": words(origins)}))).await?; }
    if let Some(r) = change.get("realtime") { let r = if r.is_null() { json!({}) } else { r.clone() }; s.app.set_setting("realtime", &r).await?; s.app.tell("realtime").await?; }
    s.app.set_setting("gate", &serde_json::to_value(&gate).map_err(Error::internal)?).await?;
    s.app.set_setting("values", &Value::Object(values)).await?;
    s.app.changed(Changed::Keys).await?;
    s.audit("settings.updated", "settings", json!({"changed": change.keys().collect::<Vec<_>>()})).await
}

// ---- how people sign in

/// What the pages start from (`AUTH_DEFAULTS` there), of what this server does not do. A choice equal to it asks for nothing.
fn unsupported() -> Value {
    json!({"token_profiles": [], "signup_form": {"sign_in_with": ["email"], "attributes": {}, "custom": [], "steps": "auto"}, "legal": {}, "captcha": null, "directory": {
        "passwords": {"history": 0, "max_age_days": 0, "breach_check": false}, "recovery": {"enabled": true, "link_minutes": 60, "revoke_sessions": true, "notify_change": true},
        "mfa": {"totp": true, "backup_codes": true, "backup_code_count": 10, "email_code_minutes": 10, "grace_days": 0}, "devices": {"track": true, "notify_new": false, "remember_days": 0, "max_per_user": 0}, "api_keys": {"enabled": false, "max_per_user": 10, "max_days": 365, "scoped": true},
        "avatars": {"enabled": true, "bucket": "avatars", "max_kb": 2048}, "machines": {"enabled": false, "max_machines": 25, "max_keys_per_machine": 5, "max_days": 365, "token_minutes": 15}, "claims": {"mode": "all"}, "organizations": {"domains": true}}})
}
fn called(path: &str) -> &str {
    match path {
        p if p.starts_with("token_profiles") => "Token profiles", p if p.starts_with("signup_form") => "Asking for more at sign-up", p if p.starts_with("legal") => "Terms people must accept", p if p.starts_with("captcha") => "Bot protection",
        "directory.passwords.history" => "Remembering old passwords", "directory.passwords.max_age_days" => "Passwords that expire", "directory.passwords.breach_check" => "Checking for leaked passwords",
        p if p.starts_with("directory.recovery") => "Changing how a new password is asked for", p if p.starts_with("directory.mfa") => "This choice for the second step", p if p.starts_with("directory.devices") => "Device rules", p if p.starts_with("directory.api_keys") => "API keys of people",
        p if p.starts_with("directory.avatars") => "Changing where profile pictures are kept", p if p.starts_with("directory.machines") => "Machine identities", p if p.starts_with("directory.claims") => "Choosing what tokens say", "directory.organizations.domains" => "Domains of organizations", _ => "This setting",
    }
}
/// Refuses what the server would not do, so that nothing on a page is only for show.
fn refuse(usual: &Value, before: &Value, after: &Value, path: &str) -> Result<()> {
    match usual {
        Value::Object(fields) if !fields.is_empty() => { for (name, usual) in fields { if let Some(after) = after.get(name) { refuse(usual, &before[name.as_str()], after, &if path.is_empty() { name.clone() } else { format!("{path}.{name}") })?; } } Ok(()) }
        _ if after == usual || after == before || after.is_null() || matches!(after, Value::Object(o) if o.is_empty()) => Ok(()),
        _ => Err(later(called(path))),
    }
}
fn single(text: &str) -> String { text.replace("{{", "{").replace("}}", "}") }
fn double(text: &str) -> String { text.replace('{', "{{").replace('}', "}}") }
async fn auth(s: &S) -> Result<Value> {
    let v = s.get("/auth/v1/manage/settings").await?;
    let (policy, methods, mfa, orgs) = (&v["password_policy"], &v["methods"], &v["mfa"], &v["orgs"]);
    let providers: Map<String, Value> = s.get("/auth/v1/manage/providers").await?["data"].as_array().into_iter().flatten().filter(|p| p["configured"] == true).map(|p| {
        let mut p = p.clone();
        let name = text(&p, "name").to_owned();
        // the secret is never shown; what stands for it can be sent back
        if p["has_secret"] == true { p["client_secret"] = HELD.into(); }
        if let Some(p) = p.as_object_mut() { for own in ["name", "has_secret", "configured"] { p.remove(own); } }
        (name, p)
    }).collect();
    let emails: Map<String, Value> = s.rows("SELECT jsonb_build_object('name', name, 'subject', subject, 'text', text) FROM auth.templates", &[]).await?.iter().filter_map(|t| {
        let (kind, ..) = MAILS.iter().find(|(_, ours, _)| *ours == text(t, "name"))?;
        Some(((*kind).to_owned(), json!({"subject": single(text(t, "subject")), "text": single(text(t, "text"))})))
    }).collect();
    Ok(json!({
        "signup_enabled": v["signup_enabled"], "require_email_verification": v["email_verification_required"].as_bool().unwrap_or(v["email_ready"] == true), "password_policy": if policy["no_common"] == true { "strict" } else { "basic" }, "password_min_length": policy["min_length"],
        "password_rules": {"upper": policy["upper"], "lower": policy["lower"], "digit": policy["digit"], "symbol": policy["symbol"]}, "access_ttl": v["access_token_seconds"], "refresh_ttl": v["session_days"].as_i64().unwrap_or(30) * 86_400,
        "magic_link_enabled": methods["magic_link"], "email_code_enabled": methods["email_code"], "anonymous_enabled": methods["anonymous"], "passkeys_enabled": methods["passkeys"], "passkey_rp_id": v["passkey_domain"], "mfa_enabled": mfa["enabled"],
        "site_url": v["site_url"], "redirect_urls": v["redirect_urls"], "providers": providers, "default_roles": v["default_roles"], "emails": emails, "lockout_threshold": v["lockout"]["attempts"], "lockout_minutes": v["lockout"]["minutes"],
        "allowed_email_domains": v["allowed_email_domains"], "blocked_email_domains": v["blocked_email_domains"], "max_sessions": v["max_sessions"],
        "directory": {"passwords": {"max_length": policy["max_length"], "min_unique": policy["min_unique"], "forbid_personal": policy["no_personal"], "history": 0, "max_age_days": 0, "breach_check": false},
            "mfa": {"totp": true, "email": mfa["email"], "backup_codes": true, "backup_code_count": 10, "email_code_minutes": 10, "require": if mfa["required"] == true { "all" } else { "off" }, "grace_days": 0},
            "organizations": {"create": orgs["create"], "max_per_user": orgs["max_per_user"], "custom_roles": orgs["custom_roles"], "max_custom_roles": orgs["max_custom_roles"], "domains": true}},
    }))
}
const HELD: &str = "••••••••";
/// The whole block comes back each time; only what is in it and differs is changed.
async fn change_auth(s: &S, after: &Value) -> Result<()> {
    let before = auth(s).await?;
    refuse(&unsupported(), &before, after, "")?;
    if after["directory"]["mfa"]["require"] == "admins" { return Err(later("Asking only admins for a second step")); }
    let mut change = Map::new();
    let mut put = |path: &[&str], value: Value| {
        let mut at = &mut change;
        for part in &path[..path.len() - 1] { at = match at.entry(*part).or_insert_with(|| json!({})) { Value::Object(o) => o, _ => return }; }
        at.insert(path[path.len() - 1].to_owned(), value);
    };
    let is = |path: &[&str]| -> Option<Value> { let (mut now, mut was) = (after, &before); for part in path { now = now.get(*part)?; was = &was[*part]; } (now != was).then(|| now.clone()) };
    for (from, to) in [(&["signup_enabled"][..], &["signup_enabled"][..]), (&["require_email_verification"], &["email_verification_required"]), (&["password_min_length"], &["password_policy", "min_length"]), (&["access_ttl"], &["access_token_seconds"]),
        (&["password_rules", "upper"], &["password_policy", "upper"]), (&["password_rules", "lower"], &["password_policy", "lower"]), (&["password_rules", "digit"], &["password_policy", "digit"]), (&["password_rules", "symbol"], &["password_policy", "symbol"]),
        (&["magic_link_enabled"], &["methods", "magic_link"]), (&["email_code_enabled"], &["methods", "email_code"]), (&["anonymous_enabled"], &["methods", "anonymous"]), (&["passkeys_enabled"], &["methods", "passkeys"]), (&["passkey_rp_id"], &["passkey_domain"]),
        (&["mfa_enabled"], &["mfa", "enabled"]), (&["site_url"], &["site_url"]), (&["redirect_urls"], &["redirect_urls"]), (&["default_roles"], &["default_roles"]), (&["lockout_threshold"], &["lockout", "attempts"]), (&["lockout_minutes"], &["lockout", "minutes"]),
        (&["allowed_email_domains"], &["allowed_email_domains"]), (&["blocked_email_domains"], &["blocked_email_domains"]), (&["directory", "passwords", "max_length"], &["password_policy", "max_length"]), (&["directory", "passwords", "min_unique"], &["password_policy", "min_unique"]),
        (&["directory", "passwords", "forbid_personal"], &["password_policy", "no_personal"]), (&["directory", "mfa", "email"], &["mfa", "email"]), (&["directory", "organizations", "create"], &["orgs", "create"]), (&["directory", "organizations", "max_per_user"], &["orgs", "max_per_user"]),
        (&["directory", "organizations", "custom_roles"], &["orgs", "custom_roles"]), (&["directory", "organizations", "max_custom_roles"], &["orgs", "max_custom_roles"])] { if let Some(value) = is(from) { put(to, value); } }
    if let Some(v) = is(&["password_policy"]) { put(&["password_policy", "no_common"], (v == "strict").into()); }
    if let Some(v) = is(&["refresh_ttl"]) { put(&["session_days"], ((v.as_i64().unwrap_or(0) + 86_399) / 86_400).max(1).into()); }
    // there "none" is 0
    if let Some(v) = is(&["max_sessions"]) { put(&["max_sessions"], if v == 0 { 1000.into() } else { v }); }
    if let Some(v) = is(&["directory", "mfa", "require"]) { put(&["mfa", "required"], (v == "all").into()); }
    if !change.is_empty() { s.ask("PATCH", "/auth/v1/manage/settings", Some(Value::Object(change))).await?; }
    if let Some(providers) = after["providers"].as_object() {
        let was = before["providers"].as_object().cloned().unwrap_or_default();
        for (name, p) in providers.iter().filter(|(name, p)| was.get(*name) != Some(*p)) {
            let mut p = p.clone();
            for secret in ["client_secret", "private_key"] {
                match p[secret].as_str() { Some("") | Some(HELD) => { p.as_object_mut().map(|p| p.remove(secret)); } Some(given) => if let Some(from) = given.strip_prefix("secret://") { p[secret] = value(s, from).await?.into(); }, None => {} }
            }
            if let Some(key) = p.as_object_mut().and_then(|p| p.remove("private_key")) { p["client_secret"] = key; }
            if ["authorize_endpoint", "token_endpoint", "userinfo_endpoint"].iter().any(|e| p[*e].as_str().is_some_and(|v| !v.is_empty())) && p["issuer"].as_str().is_none_or(str::is_empty) { return Err(Error::invalid("This server finds a provider's addresses by itself. Give its issuer, the address its sign-in belongs to.")); }
            if let Some(p) = p.as_object_mut() { for own in ["authorize_endpoint", "token_endpoint", "userinfo_endpoint", "callback_url"] { p.remove(own); } }
            s.ask("PUT", &format!("/auth/v1/manage/providers/{}", encode(name)), Some(p)).await?;
        }
        for name in was.keys().filter(|n| !providers.contains_key(*n)) { s.ask("DELETE", &format!("/auth/v1/manage/providers/{}", encode(name)), None).await?; }
    }
    if let Some(emails) = after["emails"].as_object() {
        let was = before["emails"].as_object().cloned().unwrap_or_default();
        for (kind, own) in emails.iter().filter(|(kind, own)| was.get(*kind) != Some(*own)) { save_email(s, kind, own).await?; }
        for kind in was.keys().filter(|k| !emails.contains_key(*k)) { if let Some((_, ours, _)) = MAILS.iter().find(|(k, ..)| k == kind) { s.ask("DELETE", &format!("/auth/v1/manage/templates/{ours}"), None).await?; } }
    }
    Ok(())
}
/// The pages write plain words; the email gets the look the others have.
async fn save_email(s: &S, kind: &str, own: &Value) -> Result<()> {
    let (_, ours, _) = MAILS.iter().find(|(k, ..)| *k == kind).ok_or_else(|| Error::invalid(format!("There is no email called \"{kind}\".")))?;
    let at = format!("/auth/v1/manage/templates/{ours}");
    let usual = s.get(&at).await?["default"].clone();
    let or = |name: &str| own[name].as_str().filter(|w| !w.trim().is_empty()).map_or_else(|| text(&usual, name).to_owned(), double);
    let (subject, words) = (or("subject"), or("text"));
    let safe = |t: &str| t.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;");
    let html: String = words.split("\n\n").map(str::trim).filter(|p| !p.is_empty()).map(|p| match p {
        p if p.contains("{{link}}") => { let label = p.replace("{{link}}", "").trim().trim_end_matches(':').trim().to_owned(); format!("<p style=\"margin:0 0 20px\"><a href=\"{{{{link}}}}\" style=\"display:inline-block;padding:10px 18px;border-radius:8px;background:#18181b;color:#fff;text-decoration:none\">{}</a></p>", if label.is_empty() || label.len() > 60 { "Continue".into() } else { safe(&label) }) }
        "{{code}}" => "<p style=\"margin:0 0 20px;font-size:28px;font-weight:600;letter-spacing:4px\">{{code}}</p>".into(),
        p => format!("<p style=\"margin:0 0 20px\">{}</p>", safe(p).replace('\n', "<br>")),
    }).collect();
    let html = format!("<!doctype html><html><body style=\"margin:0;padding:32px 16px;background:#fff;color:#18181b;font:15px/1.5 system-ui,sans-serif\"><div style=\"max-width:460px;margin:0 auto\">{html}</div></body></html>");
    s.ask("PUT", &at, Some(json!({"subject": subject, "text": words, "html": html}))).await?;
    Ok(())
}

// ---- API keys

fn time(v: &Value) -> Result<Option<DateTime<Utc>>> { match v.as_str().filter(|t| !t.is_empty()) { None => Ok(None), Some(t) => t.parse().map(Some).map_err(|_| Error::invalid("expires_at is a time such as 2026-01-31T12:00:00Z.")) } }
async fn keys(s: &S, method: &str, p: &[&str], body: Value) -> Result<Answer> {
    let one = async |id: &str| -> Result<Value> { s.row(&format!("SELECT {KEY} FROM pb.api_keys WHERE id = $1"), &[&id]).await?.ok_or_else(|| Error::not_found("There is no such key.")) };
    Ok(match (method, p) {
        ("GET", []) => json!({"data": s.rows(&format!("SELECT {KEY} FROM pb.api_keys ORDER BY created_at DESC LIMIT 500"), &[]).await?}),
        ("POST", []) => {
            let (name, kind) = (text(&body, "name").trim(), text(&body, "role"));
            if name.is_empty() || name.chars().count() > 100 { return Err(Error::invalid("A key needs a name of up to 100 letters.")); }
            if !matches!(kind, "publishable" | "secret") { return Err(Error::invalid("A key is publishable or secret.")); }
            make(s, name, kind, &scopes::check(&words(&body["scopes"]), kind == "secret")?, &words(&body["allowed_ips"]), &words(&body["allowed_routes"]), time(&body["expires_at"])?).await?
        }
        ("POST", [id, "rotate"]) => {
            let old = one(id).await?;
            if old["active"] != true { return Err(Error::conflict("This key does not work any more. Make a new one.")); }
            let hours = body["grace_hours"].as_i64().unwrap_or(0).clamp(0, 720) as i32;
            let made = make(s, text(&old, "name"), text(&old, "role"), &words(&old["scopes"]), &words(&old["allowed_ips"]), &words(&old["allowed_routes"]), time(&old["expires_at"])?).await?;
            s.db().await?.execute("UPDATE pb.api_keys SET revoked_at = now() + make_interval(hours => $2) WHERE id = $1", &[id, &hours]).await?;
            s.app.changed(Changed::Keys).await?;
            s.audit("key.rotated", text(&old, "name"), json!({"grace_hours": hours})).await?;
            made
        }
        ("POST", [id, "revoke"]) | ("DELETE", [id]) => {
            let old = one(id).await?;
            s.db().await?.execute("UPDATE pb.api_keys SET revoked_at = now() WHERE id = $1 AND (revoked_at IS NULL OR revoked_at > now())", &[id]).await?;
            s.app.changed(Changed::Keys).await?;
            s.audit("key.revoked", text(&old, "name"), json!({})).await?;
            one(id).await?
        }
        _ => return Err(nothing()),
    }.into())
}
async fn make(s: &S, name: &str, kind: &str, scopes: &[String], ips: &[String], routes: &[String], until: Option<DateTime<Utc>>) -> Result<Value> {
    if let Some(bad) = ips.iter().find(|ip| ip.split('/').next().is_none_or(|b| b.parse::<std::net::IpAddr>().is_err())) { return Err(Error::invalid(format!("\"{bad}\" is not an address or a range, such as 203.0.113.0/24."))); }
    if let Some(bad) = routes.iter().find(|r| !r.rsplit(char::is_whitespace).next().is_some_and(|p| p.starts_with('/')) || r.split_whitespace().count() > 2) { return Err(Error::invalid(format!("\"{bad}\" is not a route, such as GET /rest/v1/*."))); }
    if until.is_some_and(|u| u <= Utc::now()) { return Err(Error::invalid("The key would have run out already.")); }
    let mut client = s.db().await?;
    let tx = client.transaction().await?;
    let (id, key) = Keys::make(&tx, name, kind, s.ctx.actor()).await?;
    let mut made: Value = tx.query_one(&format!("UPDATE pb.api_keys SET scopes = $2, allowed_ips = $3, allowed_routes = $4, expires_at = $5 WHERE id = $1 RETURNING {KEY}"), &[&id, &scopes, &ips, &routes, &until]).await?.get(0);
    kernel::app::audit(&tx, &s.ctx, "key.created", name, json!({"kind": kind, "scopes": scopes})).await?;
    tx.commit().await?;
    s.app.changed(Changed::Keys).await?;
    made["key"] = key.into();
    Ok(made)
}

// ---- secrets: the values functions read, with the last one kept

async fn value(s: &S, name: &str) -> Result<String> { s.app.secret(name).await?.ok_or_else(|| Error::invalid(format!("There is no secret called {name}."))) }
async fn secrets(s: &S, method: &str, p: &[&str], body: Value) -> Result<Answer> {
    let from = "fn.env e LEFT JOIN studio.secrets s ON s.name = e.name";
    let one = async |name: &str| -> Result<Value> { s.row(&format!("SELECT {SECRET} FROM {from} WHERE e.name = $1"), &[&name]).await?.ok_or_else(|| Error::not_found("There is no such secret.")) };
    // the old value goes beside the new one before that is written
    let put = async |name: &str, value: &str| -> Result<()> {
        s.db().await?.execute("INSERT INTO studio.secrets (name, version, previous, updated_by, rotated_at) SELECT $1, CASE WHEN e.name IS NULL THEN 1 ELSE 2 END, e.sealed, $2, now() FROM (SELECT 1) x LEFT JOIN fn.env e ON e.name = $1
            ON CONFLICT (name) DO UPDATE SET version = studio.secrets.version + 1, previous = excluded.previous, updated_by = excluded.updated_by, rotated_at = now()", &[&name, &s.ctx.actor()]).await?;
        s.ask("PUT", "/functions/v1/manage/values", Some(Value::Object(Map::from_iter([(name.to_owned(), value.into())])))).await?;
        Ok(())
    };
    let every = |v: &Value| -> Result<Option<i32>> { match v.as_i64() { None | Some(0) => Ok(None), Some(n) if (1..=3650).contains(&n) => Ok(Some(n as i32)), _ => Err(Error::invalid("A reminder comes after 1 to 3650 days.")) } };
    Ok(match (method, p) {
        ("GET", []) => json!({"data": s.rows(&format!("SELECT {SECRET} FROM {from} ORDER BY e.name"), &[]).await?}),
        ("GET", [name]) => one(name).await?,
        ("PUT", [name]) => {
            if name.is_empty() || name.len() > 128 || !name.starts_with(|c: char| c.is_ascii_uppercase()) || !name.chars().all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_') { return Err(Error::invalid("A secret's name is in capitals, such as STRIPE_KEY.")); }
            let every = every(&body["rotate_every_days"])?;
            put(name, body["value"].as_str().filter(|v| !v.is_empty()).ok_or_else(|| Error::invalid("A secret needs a value."))?).await?;
            s.db().await?.execute("UPDATE studio.secrets SET description = coalesce($2, description), rotate_every_days = coalesce($3, rotate_every_days) WHERE name = $1", &[name, &body["description"].as_str(), &every]).await?;
            s.audit("secret.set", name, json!({})).await?;
            json!({"name": name, "reference": format!("secret://{name}")})
        }
        ("PATCH", [name]) => {
            one(name).await?;
            let days = every(&body["rotate_every_days"])?;
            s.db().await?.execute("INSERT INTO studio.secrets (name, description, rotate_every_days, rotated_at) SELECT name, coalesce($2, ''), $3, updated_at FROM fn.env WHERE name = $1 ON CONFLICT (name) DO UPDATE SET description = coalesce($2, studio.secrets.description), rotate_every_days = CASE WHEN $4 THEN $3 ELSE studio.secrets.rotate_every_days END",
                &[name, &body["description"].as_str(), &days, &!body["rotate_every_days"].is_null()]).await?;
            s.audit("secret.updated", name, json!({})).await?;
            one(name).await?
        }
        ("POST", [name, "rotate"]) => {
            one(name).await?;
            let given = body["value"].as_str().filter(|v| !v.is_empty());
            let new = given.map_or_else(|| kernel::crypto::word(32), str::to_owned);
            put(name, &new).await?;
            let version = one(name).await?["version"].clone();
            s.audit("secret.rotated", name, json!({"version": version})).await?;
            // one we made is shown once, here
            if given.is_some() { json!({"name": name, "version": version}) } else { json!({"name": name, "version": version, "value": new}) }
        }
        ("POST", [name, "rollback"]) => {
            let old: Vec<u8> = s.db().await?.query_opt("SELECT previous FROM studio.secrets WHERE name = $1 AND previous IS NOT NULL", &[name]).await?.ok_or_else(|| Error::not_found("There is no earlier value to go back to."))?.get(0);
            let old = s.app.seal.open(&format!("value {name}"), &old).map_err(Error::internal)?;
            put(name, &String::from_utf8_lossy(&old)).await?;
            s.audit("secret.rolled_back", name, json!({})).await?;
            json!({"name": name, "version": one(name).await?["version"]})
        }
        ("DELETE", [name]) => {
            one(name).await?;
            s.ask("DELETE", &format!("/functions/v1/manage/values/{}", encode(name)), None).await?;
            s.db().await?.execute("DELETE FROM studio.secrets WHERE name = $1", &[name]).await?;
            s.audit("secret.deleted", name, json!({})).await?;
            json!({"ok": true})
        }
        _ => return Err(nothing()),
    }.into())
}

// ---- what to look at

async fn advice(s: &S, minutes: i64) -> Result<Value> {
    let window = if minutes == 60 { "the last hour".to_owned() } else { format!("the last {minutes} minutes") };
    let m = minutes as i32;
    let mut found = Vec::new();
    let mut say = |severity: &str, area: &str, title: &str, message: String, page: &str| found.push(json!({"severity": severity, "area": area, "title": title, "message": message, "page": page}));
    let client = s.db().await?;
    let r = client.query_one("SELECT coalesce(sum(n), 0)::bigint, coalesce(sum(n) FILTER (WHERE cls = 5), 0)::bigint FROM control.sums WHERE bucket >= now() - make_interval(mins => $1)", &[&m]).await?;
    let (total, failed): (i64, i64) = (r.get(0), r.get(1));
    let part = |some: i64, all: i64| some as f64 / all.max(1) as f64;
    if total >= 20 && part(failed, total) >= 0.05 { say(if part(failed, total) >= 0.2 { "critical" } else { "warning" }, "requests", "Requests are failing", format!("{:.0}% of {total} requests in {window} ended in a server error.", 100.0 * part(failed, total)), "observability#errors"); }
    let limited: i64 = client.query_one("SELECT coalesce(sum(n), 0)::bigint FROM control.dims WHERE dim = 'status' AND name = '429' AND bucket >= now() - make_interval(mins => $1)", &[&m]).await?.get(0);
    if limited >= 10 { say("warning", "requests", "Requests are being rate limited", format!("{limited} requests in {window} were refused with 429 Too Many Requests."), "observability#requests"); }
    let r = client.query_one("SELECT count(*), count(*) FILTER (WHERE failed) FROM fn.calls WHERE at >= now() - make_interval(mins => $1)", &[&m]).await?;
    let (total, failed): (i64, i64) = (r.get(0), r.get(1));
    if total >= 5 && part(failed, total) >= 0.1 { say(if part(failed, total) >= 0.3 { "critical" } else { "warning" }, "functions", "Functions are failing", format!("{failed} of {total} calls to functions in {window} failed."), "functions"); }
    let r = client.query_one("SELECT count(*), count(*) FILTER (WHERE state = 'failed') FROM pb.jobs WHERE state IN ('done', 'failed') AND finished_at >= now() - make_interval(mins => $1)", &[&m]).await?;
    let (total, failed): (i64, i64) = (r.get(0), r.get(1));
    if total >= 5 && part(failed, total) >= 0.1 { say(if part(failed, total) >= 0.3 { "critical" } else { "warning" }, "jobs", "Background work is failing", format!("{failed} of {total} pieces of background work in {window} failed."), "functions"); }
    for r in client.query("SELECT target, count(*), count(*) FILTER (WHERE state = 'failed') FROM pb.jobs WHERE kind = 'webhook' AND state IN ('done', 'failed') AND finished_at >= now() - make_interval(mins => $1) GROUP BY 1 HAVING count(*) >= 3 AND 2 * count(*) FILTER (WHERE state = 'failed') >= count(*) LIMIT 20", &[&m]).await? {
        say("warning", "webhooks", "A webhook is not being delivered", format!("{} failed {} of {} deliveries in {window}.", r.get::<_, String>(0), r.get::<_, i64>(2), r.get::<_, i64>(1)), "webhooks");
    }
    let mail: i64 = client.query_one("SELECT count(*) FROM pb.jobs WHERE kind IN ('auth_mail', 'mail') AND state = 'failed' AND finished_at >= now() - make_interval(mins => $1)", &[&m]).await?.get(0);
    if mail > 0 { say("warning", "mail", "Email is not arriving", format!("{mail} emails failed in {window}."), "mail"); }
    for r in client.query("SELECT name FROM studio.secrets WHERE rotate_every_days IS NOT NULL AND now() - rotated_at >= make_interval(days => rotate_every_days) ORDER BY name LIMIT 20", &[]).await? { say("warning", "secrets", "A secret is due for a new value", format!("{} has had the same value for longer than you chose.", r.get::<_, String>(0)), "secrets"); }
    found.sort_by_key(|f| f["severity"] != "critical");
    Ok(json!({"window_minutes": minutes, "findings": found, "limits": [], "unavailable": []}))
}

// ---- pages about the project

const LANGUAGES: [&str; 6] = ["js-sdk", "curl", "javascript", "python", "go", "php"];
async fn docs(s: &S, method: &str, rest: &[&str], body: Value) -> Result<Value> {
    let kept = s.kept_one("page", "api-docs").await?.unwrap_or_else(|| json!({}));
    let or = |name: &str, usual: Value| kept.get(name).cloned().filter(|v| !v.is_null()).unwrap_or(usual);
    let options = json!({"title": or("title", "".into()), "intro": or("intro", "".into()), "sections": or("sections", json!(["tables"])), "hidden": or("hidden", json!([])), "notes": or("notes", json!({})), "default_language": or("default_language", "js-sdk".into()), "try_it": or("try_it", true.into()), "support": or("support", "".into())});
    Ok(match (method, rest) {
        ("GET", []) => {
            let tables: Vec<String> = { let catalog = s.app.catalog(); let mut t: Vec<String> = catalog.tables.keys().cloned().collect(); t.sort(); t };
            json!({"published": false, "protected": false, "options": options, "sections": ["tables"], "outline": {"tables": tables}, "languages": LANGUAGES})
        }
        ("PUT" | "PATCH" | "POST", []) => {
            if body["published"] == true || body["password"].as_str().is_some_and(|p| !p.is_empty()) { return Err(later("Publishing the API reference")); }
            let mut kept = kept;
            if let (Some(kept), Some(new)) = (kept.as_object_mut(), body.get("options").unwrap_or(&body).as_object()) { for (k, v) in new { kept.insert(k.clone(), v.clone()); } }
            s.keep("page", "api-docs", &kept).await?;
            json!({"ok": true})
        }
        ("GET", ["reference"]) => {
            let mut document = s.get("/rest/v1/manage/openapi").await?;
            let hidden: HashSet<&str> = options["hidden"].as_array().into_iter().flatten().filter_map(Value::as_str).collect();
            if let Some(paths) = document["paths"].as_object_mut() {
                paths.retain(|path, _| !path.split('/').nth(3).is_some_and(|t| hidden.contains(t)));
                for (path, methods) in paths { let table = path.split('/').nth(3).unwrap_or("data").to_owned(); for (_, m) in methods.as_object_mut().into_iter().flatten().filter(|(_, m)| m.is_object()) { m["x-pawabase-kind"] = "tables".into(); if !m["tags"].is_array() { m["tags"] = json!([table]); } } }
            }
            let name = s.get("/control/v1/settings").await?["name"].clone();
            let title = options["title"].as_str().filter(|t| !t.is_empty()).map_or_else(|| format!("{} API", name.as_str().filter(|n| !n.is_empty()).unwrap_or("Pawabase")), str::to_owned);
            json!({"title": title, "intro": options["intro"], "sections": options["sections"], "environment": "local", "full_environment": "local", "project": name, "api_url": s.url(), "version": "v1", "notes": options["notes"], "default_language": options["default_language"], "try_it": options["try_it"], "support": options["support"], "assistant": false, "document": document})
        }
        _ => return Err(nothing()),
    })
}
const PARTS: [(&str, &str, &str); 5] = [("Data API", "data", "Tables and the REST API"), ("Sign-in", "auth", "Accounts and sessions"), ("Files", "storage", "Uploads and downloads"), ("Realtime", "realtime", "Live updates"), ("Functions", "functions", "Your own code")];
async fn status_page(s: &S, method: &str, body: Value) -> Result<Value> {
    if matches!(method, "PUT" | "PATCH") { s.keep("page", "status", body.get("settings").unwrap_or(&body)).await?; s.audit("status_page.updated", "status page", json!({})).await?; } else if method != "GET" { return Err(nothing()); }
    let kept = s.kept_one("page", "status").await?;
    let settings = match kept { Some(mut k) => { if let Some(k) = k.as_object_mut() { for own in ["id", "name", "created_at", "updated_at"] { k.remove(own); } } k }
        None => json!({"enabled": false, "title": "Status", "description": "", "contact_url": "", "components": PARTS.iter().map(|(name, source, about)| json!({"name": name, "source": source, "description": about})).collect::<Vec<_>>()}) };
    Ok(json!({"settings": settings, "preview": null, "sources": PARTS.map(|p| p.1)}))
}
