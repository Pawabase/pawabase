//! The second step: an authenticator app (TOTP, RFC 6238), codes by email, and recovery codes for when both are gone.

use std::{sync::Arc, time::Duration};
use axum::{Json, Router, routing::{get, post}};
use deadpool_postgres::GenericClient;
use hmac::{Hmac, Mac};
use kernel::{App, Ctx, Error, Result, crypto::{same, sha256}, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use sha1::Sha1;
use crate::{codes::{self, spent, wrong_code}, config::Settings, history::{self, Entry}, service::{Body, Svc}, sessions::Proof, users::User};

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/mfa", get(status)).route("/auth/v1/mfa/totp/enroll", post(enroll)).route("/auth/v1/mfa/totp/verify", post(confirm)).route("/auth/v1/mfa/email/enroll", post(enroll_email))
        .route("/auth/v1/mfa/verify", post(step_up)).route("/auth/v1/mfa/challenge", post(send_code)).route("/auth/v1/mfa/setup/start", post(setup_start)).route("/auth/v1/mfa/setup/complete", post(setup_complete))
        .route("/auth/v1/mfa/disable", post(disable)).route("/auth/v1/mfa/recovery-codes", post(new_recovery_codes))
}
const RECOVERY_CODES: usize = 10;
const STEP: i64 = 30;
const ALPHABET: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

fn base32(bytes: &[u8]) -> String {
    let (mut out, mut held, mut bits) = (String::new(), 0u32, 0);
    for byte in bytes { held = held << 8 | u32::from(*byte); bits += 8; while bits >= 5 { bits -= 5; out.push(ALPHABET[(held >> bits & 31) as usize] as char); } held &= (1 << bits) - 1; }
    if bits > 0 { out.push(ALPHABET[(held << (5 - bits) & 31) as usize] as char); }
    out
}
/// The six digits an authenticator shows at a step.
pub fn totp(secret: &[u8], step: i64) -> String {
    let mut mac = Hmac::<Sha1>::new_from_slice(secret).expect("any length");
    mac.update(&step.to_be_bytes());
    let hash = mac.finalize().into_bytes();
    let at = (hash[19] & 15) as usize;
    format!("{:06}", (u32::from_be_bytes([hash[at], hash[at + 1], hash[at + 2], hash[at + 3]]) & 0x7fff_ffff) % 1_000_000)
}
pub fn offered(settings: &Settings) -> Vec<&'static str> { if settings.mfa.email { vec!["totp", "email"] } else { vec!["totp"] } }
/// What someone can answer the second step with.
pub async fn kinds(client: &impl GenericClient, user: &str) -> Result<Vec<String>> {
    Ok(client.query("SELECT kind FROM (SELECT DISTINCT kind, kind = 'email' AS last FROM auth.mfa_factors WHERE user_id = $1 AND confirmed_at IS NOT NULL ORDER BY 2) k
        UNION ALL SELECT 'recovery_code' WHERE EXISTS (SELECT 1 FROM auth.recovery_codes WHERE user_id = $1 AND used_at IS NULL)", &[&user]).await?.iter().map(|r| r.get(0)).collect())
}

impl Svc {
    /// So many tries at one person's second step, however many sign-ins they are spread over.
    fn mfa_tries(&self, user: &str) -> Result<()> {
        self.most("mfa", user, 10, Duration::from_secs(900))?;
        self.most("mfa-day", user, 50, Duration::from_secs(86_400))
    }
    fn mfa_good(&self, user: &str) { self.forgive("mfa", user); self.forgive("mfa-day", user); }

    /// A code from an app. Its step is written down in the same statement that accepts it, so it works once.
    async fn check_totp(&self, client: &impl GenericClient, factor: &str, sealed: &[u8], code: &str) -> Result<bool> {
        let secret = self.app.seal.open("totp", sealed)?;
        let now = chrono::Utc::now().timestamp() / STEP;
        for step in [now, now - 1, now + 1] {
            if same(&totp(&secret, step), code) { return Ok(client.execute("UPDATE auth.mfa_factors SET last_step = $2 WHERE id = $1 AND last_step < $2", &[&factor, &step]).await? == 1); }
        }
        Ok(false)
    }
    /// Which of someone's second steps a code answers, using it up.
    async fn answers(&self, client: &impl GenericClient, user: &str, code: &str) -> Result<Option<&'static str>> {
        let code = code.trim().replace(' ', "");
        if code.len() == 6 && code.bytes().all(|b| b.is_ascii_digit()) {
            for row in client.query("SELECT id, kind, sealed FROM auth.mfa_factors WHERE user_id = $1 AND confirmed_at IS NOT NULL ORDER BY kind DESC", &[&user]).await? {
                let (id, kind): (String, String) = (row.get(0), row.get(1));
                if kind == "totp" { if self.check_totp(client, &id, row.get(2), &code).await? { return Ok(Some("totp")); } }
                else if self.take_digits(client, codes::MFA_EMAIL, user, &code).await?.is_some() { return Ok(Some("email")); }
            }
            return Ok(None);
        }
        let used = client.execute("UPDATE auth.recovery_codes SET used_at = now() WHERE user_id = $1 AND hash = $2 AND used_at IS NULL", &[&user, &recovery_hash(user, &code)]).await?;
        Ok((used == 1).then_some("recovery_code"))
    }
    /// Puts away the first code's proof that a new second step works. Gives back recovery codes when there were none.
    async fn confirm_factor(&self, client: &mut deadpool_postgres::Object, user: &User, code: &str) -> Result<Vec<String>> {
        let code = code.trim().replace(' ', "");
        let tx = client.transaction().await?;
        let row = tx.query_opt("SELECT id, kind, sealed FROM auth.mfa_factors WHERE user_id = $1 AND confirmed_at IS NULL ORDER BY created_at DESC LIMIT 1 FOR UPDATE", &[&user.id]).await?.ok_or_else(|| Error::invalid("Start setting up a second step first.").code("not_enrolling"))?;
        let (id, kind): (String, String) = (row.get(0), row.get(1));
        let good = if kind == "totp" { self.check_totp(&tx, &id, row.get(2), &code).await? } else { self.take_digits(&tx, codes::MFA_EMAIL, &user.id, &code).await?.is_some() };
        // a wrong try at the emailed code stays counted
        if !good { tx.commit().await?; return Err(wrong_code()); }
        tx.execute("DELETE FROM auth.mfa_factors WHERE user_id = $1 AND id <> $2 AND (kind = $3 OR confirmed_at IS NULL)", &[&user.id, &id, &kind]).await?;
        tx.execute("UPDATE auth.mfa_factors SET confirmed_at = now() WHERE id = $1", &[&id]).await?;
        let left: i64 = tx.query_one("SELECT count(*) FROM auth.recovery_codes WHERE user_id = $1 AND used_at IS NULL", &[&user.id]).await?.get(0);
        let fresh = if left == 0 { fresh_codes(&tx, &user.id).await? } else { vec![] };
        Events::emit(&tx, "auth.user.mfa_enabled", &json!({"user_id": user.id}), Some(&user.id), 0).await?;
        tx.commit().await?;
        self.app.events.wake();
        Ok(fresh)
    }
    /// Starts setting one up; what to show comes back.
    async fn begin(&self, client: &impl GenericClient, settings: &Settings, user: &User, method: &str) -> Result<Value> {
        if !settings.mfa.enabled || !offered(settings).contains(&method) { return Err(Error::forbidden("This second step is turned off.").code("mfa_disabled")); }
        let email = user.email.as_deref().filter(|_| !user.anonymous).ok_or_else(|| Error::conflict("A guest makes a full account first.").code("anonymous"))?;
        if method == "email" && user.email_verified_at.is_none() { return Err(Error::conflict("Confirm your email address first.").code("email_not_verified")); }
        client.execute("DELETE FROM auth.mfa_factors WHERE user_id = $1 AND confirmed_at IS NULL", &[&user.id]).await?;
        let id = kernel::id();
        if method == "email" {
            crate::mail::not_too_many(self, email)?;
            client.execute("INSERT INTO auth.mfa_factors (id, user_id, kind) VALUES ($1, $2, 'email')", &[&id, &user.id]).await?;
            self.queue_mail(client, "mfa_code", email, json!({"user_id": user.id})).await?;
            return Ok(json!({"method": "email", "factor_id": id, "sent_to": email}));
        }
        let secret: [u8; 20] = rand::random();
        client.execute("INSERT INTO auth.mfa_factors (id, user_id, kind, sealed) VALUES ($1, $2, 'totp', $3)", &[&id, &user.id, &self.app.seal.seal("totp", &secret)]).await?;
        let mut uri = url::Url::parse("otpauth://totp").map_err(Error::internal)?;
        uri.set_path(&format!("{}:{email}", settings.project_name.replace(':', " ")));
        uri.query_pairs_mut().append_pair("secret", &base32(&secret)).append_pair("issuer", &settings.project_name);
        // authenticators read a plus as a plus
        Ok(json!({"method": "totp", "factor_id": id, "secret": base32(&secret), "otpauth_uri": uri.as_str().replace('+', "%20")}))
    }
}
/// They have 64 random bits, so a plain hash is enough.
fn recovery_hash(user: &str, code: &str) -> String { sha256(&format!("{user}:{}", code.replace('-', "").to_ascii_lowercase())) }
async fn fresh_codes(client: &impl GenericClient, user: &str) -> Result<Vec<String>> {
    let made: Vec<String> = (0..RECOVERY_CODES).map(|_| { let raw = format!("{:016x}", rand::random::<u64>()); format!("{}-{}-{}-{}", &raw[..4], &raw[4..8], &raw[8..12], &raw[12..]) }).collect();
    let hashes: Vec<String> = made.iter().map(|c| recovery_hash(user, c)).collect();
    client.execute("DELETE FROM auth.recovery_codes WHERE user_id = $1", &[&user]).await?;
    client.execute("INSERT INTO auth.recovery_codes (user_id, hash) SELECT $1, h FROM unnest($2::text[]) h", &[&user, &hashes]).await?;
    Ok(made)
}

/// The end of a sign-in that was asked for a second step.
pub async fn finish(svc: &Svc, ctx: &Ctx, token: &str, code: &str, org: Option<String>) -> Result<Value> {
    let client = svc.app.db().await?;
    let asked = codes::try_at(&client, codes::MFA, token).await?;
    let id = asked.user_id.ok_or_else(spent)?;
    svc.mfa_tries(&id)?;
    let user = User::by_id(&client, &id).await?.ok_or_else(spent)?;
    let method = asked.data["method"].as_str().unwrap_or("password").to_owned();
    let Some(used) = svc.answers(&client, &id, code).await? else {
        history::note(&client, ctx, false, Entry::of("mfa", &method, &user).because("wrong code")).await?;
        return Err(wrong_code());
    };
    codes::take(&client, codes::MFA, token).await?;
    drop(client);
    svc.mfa_good(&id);
    let org = org.or_else(|| asked.data["org"].as_str().map(str::to_owned));
    let mut answer = svc.sign_in(ctx, &user, Proof { method: &method, aal: "aal2", org: org.as_deref() }).await?;
    answer["mfa_method"] = json!(used);
    Ok(answer)
}

#[derive(Deserialize)] struct Given { code: String }
#[derive(Deserialize)] struct Asked { mfa_token: String }
#[derive(Deserialize)] struct Start { mfa_token: String, method: String }
#[derive(Deserialize)] struct Complete { mfa_token: String, code: String, org: Option<String> }

async fn status(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let left: i64 = client.query_one("SELECT count(*) FROM auth.recovery_codes WHERE user_id = $1 AND used_at IS NULL", &[&user.id]).await?.get(0);
    Ok(Json(json!({"enabled": user.mfa, "aal": ctx.user()?.aal, "factors": kinds(&client, &user.id).await?, "methods": offered(&settings), "required": settings.mfa.required, "recovery_codes_remaining": left})))
}
async fn enroll(svc: Svc, ctx: Ctx) -> Result<Json<Value>> { start(svc, ctx, "totp").await }
async fn enroll_email(svc: Svc, ctx: Ctx) -> Result<Json<Value>> { start(svc, ctx, "email").await }
async fn start(svc: Svc, ctx: Ctx, method: &str) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    svc.begin(&client, &settings, &user, method).await.map(Json)
}
async fn confirm(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    svc.mfa_tries(&user.id)?;
    let codes = svc.confirm_factor(&mut client, &user, &sent.code).await?;
    svc.mfa_good(&user.id);
    client.execute("UPDATE auth.sessions SET aal = 'aal2' WHERE id = $1", &[&ctx.user()?.session]).await?;
    history::note(&client, &ctx, true, Entry::of("mfa_enabled", "account", &user)).await?;
    Ok(Json(json!({"enabled": true, "recovery_codes": codes})))
}
/// Someone already signed in shows their second step; the next token says so.
async fn step_up(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    prove(&svc, &ctx, &client, &user, &sent.code).await?;
    client.execute("UPDATE auth.sessions SET aal = 'aal2' WHERE id = $1", &[&ctx.user()?.session]).await?;
    Ok(Json(json!({"aal": "aal2"})))
}
async fn prove(svc: &Svc, ctx: &Ctx, client: &impl GenericClient, user: &User, code: &str) -> Result<&'static str> {
    if !user.mfa { return Err(Error::conflict("This account has no second step.").code("mfa_not_enabled")); }
    svc.mfa_tries(&user.id)?;
    let Some(used) = svc.answers(client, &user.id, code).await? else {
        history::note(client, ctx, false, Entry::of("mfa", "account", user).because("wrong code")).await?;
        return Err(wrong_code());
    };
    svc.mfa_good(&user.id);
    Ok(used)
}
async fn send_code(svc: Svc, ctx: Ctx, Body(sent): Body<Asked>) -> Result<Json<Value>> {
    svc.slow(&ctx, "mail", 10)?;
    let client = svc.app.db().await?;
    let id = codes::look(&client, codes::MFA, &sent.mfa_token).await?.user_id.ok_or_else(spent)?;
    let user = User::by_id(&client, &id).await?.ok_or_else(spent)?;
    if !kinds(&client, &id).await?.iter().any(|k| k == "email") { return Err(Error::invalid("This account has no codes by email.").code("no_email_codes")); }
    let email = user.email.as_deref().ok_or_else(spent)?;
    crate::mail::not_too_many(&svc, email)?;
    svc.queue_mail(&client, "mfa_code", email, json!({"user_id": id})).await?;
    Ok(Json(json!({"sent": true})))
}
async fn setup_start(svc: Svc, ctx: Ctx, Body(sent): Body<Start>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = waiting(&client, &sent.mfa_token).await?.0;
    svc.begin(&client, &settings, &user, &sent.method).await.map(Json)
}
async fn setup_complete(svc: Svc, ctx: Ctx, Body(sent): Body<Complete>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let mut client = svc.app.db().await?;
    let (user, about) = waiting(&client, &sent.mfa_token).await?;
    svc.mfa_tries(&user.id)?;
    let codes = svc.confirm_factor(&mut client, &user, &sent.code).await?;
    codes::take(&client, codes::MFA_SETUP, &sent.mfa_token).await?;
    history::note(&client, &ctx, true, Entry::of("mfa_enabled", "setup", &user)).await?;
    let user = User::by_id(&client, &user.id).await?.ok_or_else(spent)?;
    drop(client);
    svc.mfa_good(&user.id);
    let org = sent.org.or_else(|| about["org"].as_str().map(str::to_owned));
    let mut answer = svc.sign_in(&ctx, &user, Proof { method: about["method"].as_str().unwrap_or("password"), aal: "aal2", org: org.as_deref() }).await?;
    answer["recovery_codes"] = json!(codes);
    Ok(Json(answer))
}
/// Whose sign-in waits for a second step to be set up. Someone who has one by now cannot go round it this way.
async fn waiting(client: &impl GenericClient, token: &str) -> Result<(User, Value)> {
    let code = codes::look(client, codes::MFA_SETUP, token).await?;
    let user = User::by_id(client, &code.user_id.ok_or_else(spent)?).await?.filter(|u| !u.mfa && u.blocked_at.is_none()).ok_or_else(spent)?;
    Ok((user, code.data))
}
async fn disable(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    if !user.mfa { return Ok(Json(json!({"enabled": false}))); }
    prove(&svc, &ctx, &client, &user, &sent.code).await?;
    let tx = client.transaction().await?;
    remove(&tx, &user.id).await?;
    history::note(&tx, &ctx, true, Entry::of("mfa_disabled", "account", &user)).await?;
    Events::emit(&tx, "auth.user.mfa_disabled", &json!({"user_id": user.id}), Some(&user.id), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"enabled": false})))
}
pub async fn remove(client: &impl GenericClient, user: &str) -> Result<()> {
    client.execute("DELETE FROM auth.mfa_factors WHERE user_id = $1", &[&user]).await?;
    client.execute("DELETE FROM auth.recovery_codes WHERE user_id = $1", &[&user]).await?;
    Ok(())
}
async fn new_recovery_codes(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    if sent.code.trim().replace(' ', "").len() != 6 { return Err(Error::invalid("Use a code from your authenticator: a recovery code cannot make new ones.").code("invalid_code")); }
    prove(&svc, &ctx, &client, &user, &sent.code).await?;
    let tx = client.transaction().await?;
    let codes = fresh_codes(&tx, &user.id).await?;
    history::note(&tx, &ctx, true, Entry::of("recovery_codes_made", "account", &user)).await?;
    tx.commit().await?;
    Ok(Json(json!({"recovery_codes": codes})))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn like_any_authenticator() {
        // RFC 6238, appendix B
        for (at, code) in [(59, "287082"), (1_111_111_109, "081804"), (1_234_567_890, "005924"), (20_000_000_000, "353130")] { assert_eq!(totp(b"12345678901234567890", at / STEP), code); }
        assert_eq!(base32(b"12345678901234567890"), "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ");
    }
}
