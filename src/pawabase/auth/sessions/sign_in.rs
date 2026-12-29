//! The end of every sign-in: the second step, and then a session with its tokens.

use crate::engine::{
    Ctx, Error, Result,
    allowance::Meter,
    crypto::{sha256, word},
};
use ax1s_db::{Sql, sql};
use serde_json::{Map, Value, json};

use super::store::{Ended, end};
use crate::auth::{
    codes,
    config::{Settings, TokenClaims},
    history::{self, Entry},
    hooks, mfa,
    orgs::{Access, Which},
    service::Svc,
    users::User,
};

/// How someone just showed who they are: the method, how sure it is (`aal1` or `aal2`), and the
/// organization they want to work in.
pub struct Proof<'a> {
    pub method: &'a str,
    pub aal: &'a str,
    pub org: Option<&'a str>,
}

/// A 401: whoever gets it has to sign in again.
pub fn signed_out(message: &str, code: &'static str) -> Error {
    Error::unauthorized(message).code(code)
}

impl Svc {
    /// The last step of every sign-in: tokens, or a question for the second step.
    ///
    /// Where a second step is required and there is none yet, the refusal carries a token to set
    /// one up with.
    pub async fn sign_in(&self, ctx: &Ctx, user: &User, proof: Proof<'_>) -> Result<Value> {
        user.open()?;
        let settings = self.settings().await?;
        self.at_home(&settings, user, proof.method).await?;
        if proof.aal != "aal2" && settings.mfa.enabled {
            let db = &self.app.db;
            let data = json!({"method": proof.method, "org": proof.org});
            // a device that showed it a while ago may go without; the session is still an `aal1` one
            if user.mfa && !self.trusts(ctx, &settings, user).await? {
                let token = codes::issue(db, codes::MFA, Some(&user.id), None, &data).await?;
                let factors = mfa::kinds(db, &user.id).await?;
                if !factors.iter().any(|f| f == "totp") && factors.iter().any(|f| f == "email") {
                    self.queue_mail(
                        db,
                        "mfa_code",
                        user.email.as_deref().unwrap_or_default(),
                        json!({"user_id": user.id}),
                    )
                    .await?;
                }
                history::note(db, ctx, true, Entry::of("mfa_asked", proof.method, user)).await?;
                return Ok(json!({"mfa_required": true, "mfa_token": token, "factors": factors}));
            }
            if !user.anonymous && !user.mfa && self.needs_second_step(&settings, user).await? {
                let token = codes::issue(db, codes::MFA_SETUP, Some(&user.id), None, &data).await?;
                return Err(Error::forbidden("Set up a second step to finish signing in.")
                    .code("mfa_setup_required")
                    .details(json!({"mfa_token": token, "methods": mfa::offered(&settings)})));
            }
        }
        self.start_session(ctx, &settings, user, proof).await
    }

    /// As [`Svc::sign_in`], where the client can only take a session.
    pub async fn sign_in_whole(
        &self,
        ctx: &Ctx,
        user: &User,
        proof: Proof<'_>,
        done: &str,
    ) -> Result<Value> {
        let answer = self.sign_in(ctx, user, proof).await?;
        if answer.get("mfa_required").is_some() {
            return Err(Error::forbidden(format!("{done} Now sign in with your second step."))
                .code("mfa_required")
                .details(answer));
        }
        Ok(answer)
    }

    /// Writes a session down and gives back its tokens.
    ///
    /// The account must be as it was when its password was checked: a block or a new password that
    /// came in between stops this. When someone has more sessions than allowed, the oldest end.
    async fn start_session(
        &self,
        ctx: &Ctx,
        settings: &Settings,
        user: &User,
        proof: Proof<'_>,
    ) -> Result<Value> {
        let db = &self.app.db;
        let org = match proof.org.filter(|o| !o.is_empty()) {
            None => None,
            Some(slug) => {
                let access = Access::find(db, &settings.orgs, Which::Slug(slug), &user.id)
                    .await?
                    .ok_or_else(|| {
                    Error::not_found("You are not in that organization.").code("org_not_found")
                })?;
                access.usable(proof.aal)?;
                Some(access)
            }
        };
        drop(db);
        let (id, refresh) = (uuid::Uuid::new_v4().to_string(), word(32));
        let access =
            self.access_token(settings, user, &id, proof.method, proof.aal, org.as_ref()).await;
        let db = &self.app.db;
        self.active(user).await?;
        let tx = db.begin().await?;
        // a block or a new password that came in between counts
        let made = tx
            .run(Sql::numbered(
                "INSERT INTO auth.sessions (id, user_id, method, aal, org_id, ip, user_agent, \
                    expires_at, token_until) SELECT $1, id, $3, $4, $5::bigint, $6, $7, \
                    now() + make_interval(days => $8), now() + make_interval(secs => $9) \
                    FROM auth.users WHERE id = $2 AND blocked_at IS NULL \
                    AND password IS NOT DISTINCT FROM $10 FOR NO KEY UPDATE",
                &[
                    &id,
                    &user.id,
                    &proof.method,
                    &proof.aal,
                    &org.as_ref().map(|o| o.org.id),
                    &ctx.ip,
                    &ctx.agent,
                    &(settings.session_days as i32),
                    &(settings.access_token_seconds as f64),
                    &user.password,
                ],
            ))
            .await?;
        if made == 0 {
            return Err(signed_out(
                "This account changed while you were signing in. Try again.",
                "try_again",
            ));
        }
        tx.run(sql!(
            "INSERT INTO auth.refresh_tokens (hash, session_id) VALUES ({sha256(&refresh)}, {id})"
        ))
        .await?;
        tx.run(sql!("UPDATE auth.users SET last_sign_in_at = now() WHERE id = {user.id}")).await?;
        let over: Vec<String> = tx
            .values(sql!(
                "SELECT id FROM auth.sessions WHERE user_id = {user.id} \
                    AND ended_at IS NULL AND expires_at > now() \
                    ORDER BY created_at DESC, id OFFSET {settings.max_sessions}"
            ))
            .await?;
        let over = if over.is_empty() {
            Ended::default()
        } else {
            end(&tx, "id = ANY($1)", &[&over]).await?
        };
        history::note(&tx, ctx, true, Entry::of("sign_in", proof.method, user)).await?;
        self.saw_device(&tx, ctx, settings, user).await?;
        tx.commit().await?;
        drop(db);
        self.ended(over).await?;
        Ok(wire(settings, access, refresh, &id, org.as_ref(), user))
    }

    /// Notes that someone was here this month. A new face is refused when the plan has no room for
    /// more; who was here before always gets in.
    async fn active(&self, user: &User) -> Result<()> {
        let (db, allowance) = (&self.app.db, &self.app.allowance);
        if allowance.room(Meter::Users, 1).is_err() {
            let known: bool = db
                .value(sql!(
                    "SELECT EXISTS (SELECT FROM auth.active WHERE user_id = {user.id}
                    AND month = date_trunc('month', now() AT TIME ZONE 'UTC')::date)"
                ))
                .await?;
            return if known { Ok(()) } else { allowance.room(Meter::Users, 1) };
        }
        self.seen_this_month(&user.id).await
    }

    /// Counts someone once a month.
    pub async fn seen_this_month(&self, user: &str) -> Result<()> {
        let new = self
            .app
            .db
            .run(sql!(
                "INSERT INTO auth.active (month, user_id)
                VALUES (date_trunc('month', now() AT TIME ZONE 'UTC')::date, {user})
                ON CONFLICT DO NOTHING"
            ))
            .await?;
        self.app.allowance.add(Meter::Users, new as i64);
        Ok(())
    }

    /// Signs an access token. The project's own function may add claims to it.
    pub async fn access_token(
        &self,
        settings: &Settings,
        user: &User,
        session: &str,
        method: &str,
        aal: &str,
        org: Option<&Access>,
    ) -> String {
        let mut caller = user.caller(session, aal);
        caller.org = org.map(Access::claims);
        let about = json!({
            "user": user.view(),
            "session": {"id": session, "method": method, "aal": aal},
            "org": org.map(|o| json!({"id": o.org.id, "slug": o.org.slug, "role": o.role})),
        });
        caller.profile = profile_claims(settings, user);
        caller.claims = hooks::before_token(settings.hooks.before_token.as_deref(), about).await;
        self.app.keys().sign(&crate::engine::keys::issue(
            &caller,
            &self.app.settings.public_url,
            settings.access_token_seconds,
        ))
    }
}

/// The most profile data a token carries, in bytes: it travels with every request.
const MOST_PROFILE: usize = 4 << 10;

/// The profile data the project wants in tokens. Too much of it is left out altogether, since half
/// of it would be harder to notice.
fn profile_claims(settings: &Settings, user: &User) -> Map<String, Value> {
    let Some(data) = user.user_metadata.as_object() else { return Map::new() };
    let listed = &settings.signup_form.claims;
    let mut found: Map<String, Value> = data
        .iter()
        .filter(|(key, _)| settings.token_claims == TokenClaims::All || listed.contains(key))
        .map(|(key, value)| (key.clone(), value.clone()))
        .collect();
    for (key, value) in [
        ("name", Some(&user.name)),
        ("username", Some(&user.username)),
        ("phone", user.phone.as_ref()),
    ] {
        if let Some(value) = value.filter(|_| listed.iter().any(|l| l == key)) {
            found.insert(key.into(), json!(value));
        }
    }
    if json!(found).to_string().len() > MOST_PROFILE {
        tracing::warn!(user = user.id, "the profile is too large for a token and was left out");
        return Map::new();
    }
    found
}

/// What an app gets after signing in or refreshing.
pub fn wire(
    settings: &Settings,
    access: String,
    refresh: String,
    session: &str,
    org: Option<&Access>,
    user: &User,
) -> Value {
    json!({
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": settings.access_token_seconds,
        "expires_at": chrono::Utc::now().timestamp() + settings.access_token_seconds,
        "session_id": session,
        "org": org.map(|o| &o.org.slug),
        "org_role": org.map(|o| &o.role),
        "user": user.view(),
        "terms_due": settings.terms.due(user),
    })
}
