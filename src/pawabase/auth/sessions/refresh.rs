//! New tokens for a refresh token.
//!
//! A refresh token works once. The next one is worked out from it, so two requests that send the
//! same one at the same moment (two tabs, a lost answer) get the same next one and there is only
//! ever one line of them. An old one that comes back later was copied: the session ends.

use crate::engine::{Ctx, Error, Result, crypto::sha256};
use ax1s_db::{Record, Sql, sql};
use serde_json::Value;

use super::{
    sign_in::{signed_out, wire},
    store::end,
};
use crate::auth::{
    history::{self, Entry},
    orgs::{Access, Which},
    service::Svc,
    users::User,
};

/// How many seconds the same refresh token may be sent again.
const GRACE: f64 = 10.0;

impl Svc {
    /// A new pair for a refresh token. `org`: nothing to keep the organization, or the one to work
    /// in from now on.
    ///
    /// Someone who may no longer work in the organization they were in stays signed in, without it.
    /// Asking for one they may not enter is refused, and the refresh token still works afterwards.
    pub async fn refresh(
        &self,
        ctx: &Ctx,
        token: &str,
        org: Option<Option<&str>>,
    ) -> Result<Value> {
        let settings = self.settings().await?;
        let (mut token, mut again) = (token.to_owned(), false);
        // a few steps: the same token sent again leads to the one that took its place, which is
        // given back as it is
        for _ in 0..5 {
            let db = &self.app.db;
            let hash = sha256(&token);
            let row = db
                .maybe::<Record>(sql!(
                    "SELECT t.used_at IS NOT NULL, coalesce(t.used_at > now() - \
                        make_interval(secs => {GRACE}), false), s.id, s.user_id, s.method, \
                        s.aal, s.org_id, s.ended_at IS NULL \
                        AND s.expires_at > now() FROM auth.refresh_tokens t \
                        JOIN auth.sessions s ON s.id = t.session_id \
                        WHERE t.hash = {hash}"
                ))
                .await?
                .ok_or_else(|| {
                    signed_out(
                        "This refresh token is not valid. Sign in again.",
                        "invalid_refresh_token",
                    )
                })?;
            let (used, just_now, session, user_id, method, aal, org_id, live): (
                bool,
                bool,
                String,
                String,
                String,
                String,
                Option<i64>,
                bool,
            ) = (
                row.get(0),
                row.get(1),
                row.get(2),
                row.get(3),
                row.get(4),
                row.get(5),
                row.get(6),
                row.get(7),
            );
            if !live {
                return Err(signed_out("This session has ended. Sign in again.", "session_ended"));
            }
            if used && !just_now {
                let over = end(db, "id = $1", &[&session]).await?;
                history::note(
                    db,
                    ctx,
                    false,
                    Entry {
                        kind: "session_ended",
                        method: &method,
                        user: Some(&user_id),
                        email: None,
                        reason: Some("an old refresh token was used again"),
                    },
                )
                .await?;
                drop(db);
                self.ended(over).await?;
                return Err(signed_out(
                    "This session has ended. Sign in again.",
                    "refresh_token_reused",
                ));
            }
            if used {
                (token, again) = (self.derive("refresh", &token), true);
                continue;
            }
            let user =
                User::by_id(db, &user_id).await?.filter(|u| u.blocked_at.is_none()).ok_or_else(
                    || signed_out("This session has ended. Sign in again.", "session_ended"),
                )?;
            // refused before the token is used, and not as "signed out": the session goes on as it
            // was
            let access = match org {
                Some(None) | Some(Some("")) => None,
                Some(Some(slug)) => {
                    let access = Access::find(db, &settings.orgs, Which::Slug(slug), &user.id)
                        .await?
                        .ok_or_else(|| {
                            Error::not_found("You are not in that organization.")
                                .code("org_not_found")
                        })?;
                    access.usable(&aal)?;
                    Some(access)
                }
                None => match org_id {
                    Some(id) => Access::find(db, &settings.orgs, Which::Id(id), &user.id)
                        .await?
                        .filter(|a| a.usable(&aal).is_ok()),
                    None => None,
                },
            };
            drop(db);
            let signed =
                self.access_token(&settings, &user, &session, &method, &aal, access.as_ref()).await;
            let next = if again { token.clone() } else { self.derive("refresh", &token) };
            let db = &self.app.db;
            let done = db
                .maybe::<Record>(Sql::numbered(
                    "WITH used AS (UPDATE auth.refresh_tokens SET used_at = CASE WHEN \
                        hash <> $2 THEN now() END WHERE hash = $1 AND used_at IS NULL \
                        RETURNING session_id), made AS (INSERT INTO auth.refresh_tokens \
                        (hash, session_id) SELECT $2, session_id FROM used WHERE $1 <> \
                        $2) UPDATE auth.sessions s SET refreshed_at = now(), org_id = $3, \
                        ip = $4, user_agent = coalesce($5, user_agent), \
                        token_until = greatest(token_until, now() + make_interval(secs => \
                        $6)), expires_at = CASE WHEN $8 > 0 THEN least(now() + \
                        make_interval(days => $7), created_at + make_interval(days => \
                        $8)) ELSE now() + make_interval(days => $7) END \
                        FROM used WHERE s.id = used.session_id \
                        AND s.ended_at IS NULL RETURNING s.id",
                    &[
                        &hash,
                        &sha256(&next),
                        &access.as_ref().map(|a| a.org.id),
                        &ctx.ip,
                        &ctx.agent,
                        &(settings.access_token_seconds as f64),
                        &(settings.session_days as i32),
                        &(settings.session_max_days as i32),
                    ],
                ))
                .await?;
            if done.is_some() {
                self.seen_this_month(&user.id).await?;
                return Ok(wire(&settings, signed, next, &session, access.as_ref(), &user));
            }
            // another request was a moment faster: go the way it went
        }
        Err(Error::too_many("This session is being refreshed too often.", 2))
    }
}
