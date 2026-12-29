//! What someone came back from a provider for: to add it to their account, or to sign in.

use crate::engine::{Ctx, Error, Result};
use ax1s_db::{Record, sql};
use serde_json::{Value, json};

use super::{
    arrive::Back,
    identity::{add_identity, newcomer},
    provider::Provider,
    trip::Trip,
};
use crate::auth::{
    codes::{self, spent},
    history::{self, Entry},
    mail::must_confirm,
    orgs::SSO,
    service::Svc,
    sessions::Proof,
    sso,
    users::{self, User},
};

/// How it ended: a provider was added, the app gets a code to trade, or a session.
pub enum Done {
    Linked,
    Code(String),
    In(Value),
}

/// Finds out who came back, and does what the trip was for.
///
/// An app that asked for a code gets one, unless there is a second step to answer first.
pub async fn finish(
    svc: &Svc,
    ctx: &Ctx,
    name: &str,
    state: &str,
    trip: &Trip,
    linking: Option<String>,
    sent: Back,
) -> Result<Done> {
    let failed = |why: String| {
        tracing::warn!(provider = name, why, "a sign-in with a provider did not work");
        Error::invalid("The provider did not sign you in.").code("provider_failed")
    };
    if let Some(error) = &sent.error {
        return Err(if error == "access_denied" || error.starts_with("user_cancel") {
            Error::forbidden("You did not agree.").code("access_denied")
        } else {
            failed(error.chars().take(100).collect())
        });
    }
    let provider = Provider::load(svc, name).await?.ok_or_else(|| {
        Error::not_found("This project has no such provider.").code("provider_not_found")
    })?;
    let mut profile = provider
        .profile(svc, sent.code.as_deref().ok_or_else(|| failed("no code".into()))?, state)
        .await
        .map_err(failed)?;
    if profile.name.is_empty()
        && let Some(user) = sent.user.as_deref().and_then(|u| serde_json::from_str::<Value>(u).ok())
    {
        // Apple tells the name once, in the form
        profile.name = [&user["name"]["firstName"], &user["name"]["lastName"]]
            .iter()
            .filter_map(|v| v.as_str())
            .collect::<Vec<_>>()
            .join(" ");
    }
    if profile.subject.len() > 255 {
        return Err(failed("a very long subject".into()));
    }
    if let Some(sso) = &provider.sso {
        if linking.is_some() {
            return Err(spent());
        }
        let (user, org) = sso::arrive(svc, ctx, sso, &profile).await?;
        let method = format!("{SSO}{name}");
        return hand_in(svc, ctx, trip, &user, &method, org.as_deref()).await;
    }
    let confirmed = profile.confirmed || provider.options.trust_email;
    let email = profile.email.as_deref().and_then(|e| users::email(e).ok());
    let method = format!("oauth:{name}");
    let known: Option<String> = svc
        .app
        .db
        .maybe_value(sql!(
            "UPDATE auth.identities SET last_sign_in_at = now(), email = coalesce({email}, \
                email) WHERE provider = {name} AND subject = {profile.subject} \
                RETURNING user_id"
        ))
        .await?;

    if let Some(user) = linking {
        if known.as_ref().is_some_and(|k| *k != user) {
            return Err(Error::conflict("That account belongs to someone else here.")
                .code("identity_already_linked"));
        }
        let db = &svc.app.db;
        let tx = db.begin().await?;
        // whoever asked must still be signed in
        if tx
            .maybe::<Record>(sql!(
                "SELECT 1 FROM auth.sessions s \
                    JOIN auth.users u ON u.id = s.user_id \
                    WHERE s.id = {trip.session} AND u.id = {user} AND s.ended_at IS NULL \
                    AND s.expires_at > now() AND u.blocked_at IS NULL"
            ))
            .await?
            .is_none()
        {
            return Err(
                Error::unauthorized("Your session ended in the meantime.").code("session_ended")
            );
        }
        if known.is_none() {
            add_identity(&tx, &user, name, &profile, email.as_deref()).await?;
            history::note(
                &tx,
                ctx,
                true,
                Entry {
                    kind: "identity_linked",
                    method: &method,
                    user: Some(&user),
                    email: email.as_deref(),
                    reason: None,
                },
            )
            .await?;
        }
        tx.commit().await?;
        svc.app.events.wake();
        return Ok(Done::Linked);
    }
    let user = match known {
        Some(id) => User::by_id(&svc.app.db, &id).await?.ok_or_else(spent)?,
        None => newcomer(svc, ctx, name, &profile, email, confirmed, trip).await?,
    };
    user.open()?;
    if user.email_verified_at.is_none() && must_confirm(svc, &*svc.settings().await?) {
        return Err(
            Error::forbidden("Confirm your email address first.").code("email_not_verified")
        );
    }
    hand_in(svc, ctx, trip, &user, &method, None).await
}

/// What the app gets: a code to trade, or a session.
async fn hand_in(
    svc: &Svc,
    ctx: &Ctx,
    trip: &Trip,
    user: &User,
    method: &str,
    org: Option<&str>,
) -> Result<Done> {
    if trip.code && !(user.mfa && svc.settings().await?.mfa.enabled) {
        return Ok(Done::Code(
            codes::issue(
                &svc.app.db,
                codes::EXCHANGE,
                Some(&user.id),
                None,
                &json!({"method": method, "challenge": trip.challenge, "org": org}),
            )
            .await?,
        ));
    }
    svc.sign_in(ctx, user, Proof { method, aal: "aal1", org }).await.map(Done::In)
}
