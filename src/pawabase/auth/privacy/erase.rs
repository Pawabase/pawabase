//! Forgetting one person for good.

use ax1s_db::sql;
use serde_json::{Map, Value, json};
use std::time::Duration;

use super::Request;
use crate::auth::{service::Svc, sessions, users::User};
use crate::engine::{Ctx, Result, app::audit, events::Events, people::Person};

/// Requests are written down a moment after they were answered. After this long, whatever came in
/// late is forgotten too.
const LATE: Duration = Duration::from_secs(10);

/// Deletes the account and blanks what stays, then has the other parts do the same.
///
/// History keeps that something happened, so counts stay right, but no longer to whom.
pub async fn erase(svc: &Svc, ctx: &Ctx, user: &User) -> Result<Value> {
    let who = Person { id: user.id.clone(), email: user.email.clone() };
    let (id, email) = (&who.id, &who.email);
    let db = &svc.app.db;
    let tx = db.begin().await?;
    let over = sessions::end_all(&tx, id).await?;
    let mut result = Map::new();
    let mut count = |what: &str, n: u64| {
        result.insert(what.into(), json!(n));
    };
    count("sessions", over.sessions.len() as u64);
    count("devices", tx.run(sql!("DELETE FROM auth.devices WHERE user_id = {id}")).await?);
    count(
        "sign_in_history",
        tx.run(sql!(
            "UPDATE auth.history SET user_id = NULL, email = NULL, ip = NULL, user_agent = NULL, \
                reason = NULL WHERE user_id = {id} OR lower(email) = {email}"
        ))
        .await?,
    );
    tx.run(sql!("DELETE FROM auth.codes WHERE user_id = {id} OR email = {id} OR email = {email}"))
        .await?;
    count(
        "invitations",
        tx.run(sql!("DELETE FROM auth.org_invitations WHERE lower(email) = {email}")).await?,
    );
    tx.run(sql!("UPDATE auth.org_invitations SET invited_by = NULL WHERE invited_by = {id}"))
        .await?;
    count(
        "organization_history",
        tx.run(sql!(
            "UPDATE auth.org_audit SET actor_email = CASE WHEN actor = {id} \
                OR lower(actor_email) = {email} THEN NULL ELSE actor_email END, \
                target = CASE WHEN lower(target) = {email} THEN NULL ELSE target END, \
                data = data - 'email' WHERE actor = {id} OR target = {id} \
                OR lower(actor_email) = {email} OR lower(target) = {email} \
                OR lower(data->>'email') = {email}"
        ))
        .await?,
    );
    count("accounts", tx.run(sql!("DELETE FROM auth.users WHERE id = {id}")).await?);
    // without the address: whoever listens knows people by their id
    Events::emit(
        &tx,
        "auth.user.deleted",
        &json!({"user_id": id, "email": null, "erased": true}),
        ctx.actor(),
        0,
    )
    .await?;
    audit(&tx, ctx, "user.erased", id, json!({})).await?;
    tx.commit().await?;
    svc.ended(over).await?;
    svc.keys_changed().await?;
    if let Some(email) = email {
        svc.forgive("password", email);
    }
    svc.app.events.wake();

    result.extend(svc.app.people.forget(&svc.app, &who).await?);
    let request = Request { kind: "erase", who: &who, by: ctx.actor(), result: json!(result) }
        .save(db)
        .await?;
    let app = svc.app.clone();
    tokio::spawn(async move {
        tokio::time::sleep(LATE).await;
        if let Err(error) = app.people.forget(&app, &who).await {
            tracing::error!(error = %error.message, "the last traces of someone were not erased");
        }
    });
    Ok(request)
}
