//! Sessions: the tokens someone gets, how they get new ones, and how it ends.
//!
//! A refresh token works once. The next one is worked out from it, so two requests that send the same one at the same moment (two tabs, a lost answer)
//! get the same next one and there is only ever one line of them. An old one that comes back later was copied: the session ends.

use deadpool_postgres::GenericClient;
use kernel::{Ctx, Error, Result, crypto::{sha256, word}};
use serde_json::{Value, json};
use tokio_postgres::types::ToSql;
use crate::{codes, config::Settings, history::{self, Entry}, hooks, org_access::{Access, Which}, service::Svc, users::User};

/// How long the same refresh token may be sent again.
const GRACE: f64 = 10.0;

/// How someone just showed who they are.
pub struct Proof<'a> { pub method: &'a str, pub aal: &'a str, pub org: Option<&'a str> }

fn signed_out(message: &str, code: &'static str) -> Error { Error::unauthorized(message).code(code) }

impl Svc {
    /// The last step of every sign-in: tokens, or a question for the second step.
    pub async fn sign_in(&self, ctx: &Ctx, user: &User, proof: Proof<'_>) -> Result<Value> {
        user.open()?;
        let settings = self.settings().await?;
        if proof.aal != "aal2" && settings.mfa.enabled {
            let client = self.app.db().await?;
            let data = json!({"method": proof.method, "org": proof.org});
            if user.mfa {
                let token = codes::issue(&client, codes::MFA, Some(&user.id), None, &data).await?;
                let factors = crate::mfa::kinds(&client, &user.id).await?;
                if !factors.iter().any(|f| f == "totp") && factors.iter().any(|f| f == "email") { self.queue_mail(&client, "mfa_code", user.email.as_deref().unwrap_or_default(), json!({"user_id": user.id})).await?; }
                history::note(&client, ctx, true, Entry::of("mfa_asked", proof.method, user)).await?;
                return Ok(json!({"mfa_required": true, "mfa_token": token, "factors": factors}));
            }
            if settings.mfa.required && !user.anonymous {
                let token = codes::issue(&client, codes::MFA_SETUP, Some(&user.id), None, &data).await?;
                return Err(Error::forbidden("Set up a second step to finish signing in.").code("mfa_setup_required").details(json!({"mfa_token": token, "methods": crate::mfa::offered(&settings)})));
            }
        }
        self.start_session(ctx, &settings, user, proof).await
    }
    /// As [`Svc::sign_in`], where the client can only take a session.
    pub async fn sign_in_whole(&self, ctx: &Ctx, user: &User, proof: Proof<'_>, done: &str) -> Result<Value> {
        let answer = self.sign_in(ctx, user, proof).await?;
        if answer.get("mfa_required").is_some() { return Err(Error::forbidden(format!("{done} Now sign in with your second step.")).code("mfa_required").details(answer)); }
        Ok(answer)
    }

    async fn start_session(&self, ctx: &Ctx, settings: &Settings, user: &User, proof: Proof<'_>) -> Result<Value> {
        let client = self.app.db().await?;
        let org = match proof.org.filter(|o| !o.is_empty()) {
            None => None,
            Some(slug) => { let access = Access::find(&client, &settings.orgs, Which::Slug(slug), &user.id).await?.ok_or_else(|| Error::not_found("You are not in that organization.").code("org_not_found"))?; access.usable(proof.aal)?; Some(access) }
        };
        drop(client);
        let (id, refresh) = (uuid::Uuid::new_v4().to_string(), word(32));
        let access = self.access_token(settings, user, &id, proof.method, proof.aal, org.as_ref()).await;
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        // a block or a new password that came in between counts
        let made = tx.execute("INSERT INTO auth.sessions (id, user_id, method, aal, org_id, ip, user_agent, expires_at, token_until)
            SELECT $1, id, $3, $4, $5::bigint, $6, $7, now() + make_interval(days => $8), now() + make_interval(secs => $9) FROM auth.users WHERE id = $2 AND blocked_at IS NULL AND password IS NOT DISTINCT FROM $10 FOR NO KEY UPDATE",
            &[&id, &user.id, &proof.method, &proof.aal, &org.as_ref().map(|o| o.org.id), &ctx.ip, &ctx.agent, &(settings.session_days as i32), &(settings.access_token_seconds as f64), &user.password]).await?;
        if made == 0 { return Err(signed_out("This account changed while you were signing in. Try again.", "try_again")); }
        tx.execute("INSERT INTO auth.refresh_tokens (hash, session_id) VALUES ($1, $2)", &[&sha256(&refresh), &id]).await?;
        tx.execute("UPDATE auth.users SET last_sign_in_at = now() WHERE id = $1", &[&user.id]).await?;
        let over: Vec<String> = tx.query("SELECT id FROM auth.sessions WHERE user_id = $1 AND ended_at IS NULL AND expires_at > now() ORDER BY created_at DESC, id OFFSET $2", &[&user.id, &settings.max_sessions]).await?.iter().map(|r| r.get(0)).collect();
        let over = if over.is_empty() { Ended::default() } else { end(&tx, "id = ANY($1)", &[&over]).await? };
        history::note(&tx, ctx, true, Entry::of("sign_in", proof.method, user)).await?;
        tx.commit().await?;
        drop(client);
        self.ended(over).await?;
        Ok(wire(settings, access, refresh, &id, org.as_ref(), user))
    }
    async fn access_token(&self, settings: &Settings, user: &User, session: &str, method: &str, aal: &str, org: Option<&Access>) -> String {
        let mut caller = user.caller(session, aal);
        caller.org = org.map(Access::claims);
        let about = json!({"user": user.view(), "session": {"id": session, "method": method, "aal": aal}, "org": org.map(|o| json!({"id": o.org.id, "slug": o.org.slug, "role": o.role}))});
        caller.claims = hooks::before_token(settings.hooks.before_token.as_deref(), about).await;
        self.app.keys().sign(&kernel::keys::issue(&caller, &self.app.settings.public_url, settings.access_token_seconds))
    }

    /// A new pair for a refresh token. `org`: nothing to keep the organization, or the one to work in from now on.
    pub async fn refresh(&self, ctx: &Ctx, token: &str, org: Option<Option<&str>>) -> Result<Value> {
        let settings = self.settings().await?;
        let (mut token, mut again) = (token.to_owned(), false);
        // a few steps: the same token sent again leads to the one that took its place, which is given back as it is
        for _ in 0..5 {
            let client = self.app.db().await?;
            let hash = sha256(&token);
            let sql = client.prepare_cached("SELECT t.used_at IS NOT NULL, coalesce(t.used_at > now() - make_interval(secs => $2), false), s.id, s.user_id, s.method, s.aal, s.org_id, s.ended_at IS NULL AND s.expires_at > now()
                FROM auth.refresh_tokens t JOIN auth.sessions s ON s.id = t.session_id WHERE t.hash = $1").await?;
            let row = client.query_opt(&sql, &[&hash, &GRACE]).await?.ok_or_else(|| signed_out("This refresh token is not valid. Sign in again.", "invalid_refresh_token"))?;
            let (used, just_now, session, user_id, method, aal, org_id, live): (bool, bool, String, String, String, String, Option<i64>, bool) = (row.get(0), row.get(1), row.get(2), row.get(3), row.get(4), row.get(5), row.get(6), row.get(7));
            if !live { return Err(signed_out("This session has ended. Sign in again.", "session_ended")); }
            if used && !just_now {
                let over = end(&client, "id = $1", &[&session]).await?;
                history::note(&client, ctx, false, Entry { kind: "session_ended", method: &method, user: Some(&user_id), email: None, reason: Some("an old refresh token was used again") }).await?;
                drop(client);
                self.ended(over).await?;
                return Err(signed_out("This session has ended. Sign in again.", "refresh_token_reused"));
            }
            if used { (token, again) = (self.derive("refresh", &token), true); continue; }
            let user = User::by_id(&client, &user_id).await?.filter(|u| u.blocked_at.is_none()).ok_or_else(|| signed_out("This session has ended. Sign in again.", "session_ended"))?;
            // refused before the token is used, and not as "signed out": the session goes on as it was
            let access = match org {
                Some(None) | Some(Some("")) => None,
                Some(Some(slug)) => { let access = Access::find(&client, &settings.orgs, Which::Slug(slug), &user.id).await?.ok_or_else(|| Error::not_found("You are not in that organization.").code("org_not_found"))?; access.usable(&aal)?; Some(access) }
                None => match org_id { Some(id) => Access::find(&client, &settings.orgs, Which::Id(id), &user.id).await?.filter(|a| a.usable(&aal).is_ok()), None => None },
            };
            drop(client);
            let signed = self.access_token(&settings, &user, &session, &method, &aal, access.as_ref()).await;
            let next = if again { token.clone() } else { self.derive("refresh", &token) };
            let client = self.app.db().await?;
            let sql = client.prepare_cached("WITH used AS (UPDATE auth.refresh_tokens SET used_at = CASE WHEN hash <> $2 THEN now() END WHERE hash = $1 AND used_at IS NULL RETURNING session_id),
                made AS (INSERT INTO auth.refresh_tokens (hash, session_id) SELECT $2, session_id FROM used WHERE $1 <> $2)
                UPDATE auth.sessions s SET refreshed_at = now(), org_id = $3, ip = $4, user_agent = coalesce($5, user_agent), token_until = greatest(token_until, now() + make_interval(secs => $6)),
                  expires_at = CASE WHEN $8 > 0 THEN least(now() + make_interval(days => $7), created_at + make_interval(days => $8)) ELSE now() + make_interval(days => $7) END
                FROM used WHERE s.id = used.session_id AND s.ended_at IS NULL RETURNING s.id").await?;
            let done = client.query_opt(&sql, &[&hash, &sha256(&next), &access.as_ref().map(|a| a.org.id), &ctx.ip, &ctx.agent, &(settings.access_token_seconds as f64), &(settings.session_days as i32), &(settings.session_max_days as i32)]).await?;
            if done.is_some() { return Ok(wire(&settings, signed, next, &session, access.as_ref(), &user)); }
            // another request was a moment faster: go the way it went
        }
        Err(Error::too_many("This session is being refreshed too often.", 2))
    }

    /// Tells everyone that these sessions are over: their tokens stop working now. Call it once the change is committed, and with no connection held.
    pub async fn ended(&self, over: Ended) -> Result<()> { self.app.end_sessions(&over.sessions, over.longest).await }
}

/// Sessions that ended in the database, whose tokens still have to be refused: see [`Svc::ended`].
#[derive(Default)]
#[must_use]
pub struct Ended { pub sessions: Vec<String>, longest: i64 }
/// Ends the sessions a condition holds for.
pub async fn end(client: &impl GenericClient, which: &str, params: &[&(dyn ToSql + Sync)]) -> Result<Ended> {
    let rows = client.query(&format!("UPDATE auth.sessions SET ended_at = now() WHERE ended_at IS NULL AND {which} RETURNING id, greatest(0, ceil(extract(epoch FROM token_until - now())))::bigint"), params).await?;
    Ok(Ended { sessions: rows.iter().map(|r| r.get(0)).collect(), longest: rows.iter().map(|r| r.get(1)).max().unwrap_or(0) })
}
pub async fn end_all(client: &impl GenericClient, user: &str) -> Result<Ended> { end(client, "user_id = $1", &[&user]).await }

fn wire(settings: &Settings, access: String, refresh: String, session: &str, org: Option<&Access>, user: &User) -> Value {
    json!({"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": settings.access_token_seconds, "expires_at": chrono::Utc::now().timestamp() + settings.access_token_seconds,
        "session_id": session, "org": org.map(|o| &o.org.slug), "org_role": org.map(|o| &o.role), "user": user.view()})
}
/// One person's sessions, newest first.
pub async fn list(client: &impl GenericClient, user: &str, current: Option<&str>) -> Result<Vec<Value>> {
    Ok(client.query("SELECT id, method, aal, ip, user_agent, created_at, refreshed_at FROM auth.sessions WHERE user_id = $1 AND ended_at IS NULL AND expires_at > now() ORDER BY refreshed_at DESC LIMIT 200", &[&user]).await?.iter().map(|r| {
        let id: String = r.get(0);
        json!({"current": Some(id.as_str()) == current, "id": id, "method": r.get::<_, String>(1), "aal": r.get::<_, String>(2), "ip": r.get::<_, Option<String>>(3), "user_agent": r.get::<_, Option<String>>(4),
            "created_at": r.get::<_, chrono::DateTime<chrono::Utc>>(5), "last_refreshed_at": r.get::<_, chrono::DateTime<chrono::Utc>>(6)})
    }).collect())
}
