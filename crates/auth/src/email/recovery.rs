//! A new password for someone who lost theirs.

use deadpool_postgres::GenericClient;
use kernel::{Ctx, Result, events::Events};
use serde_json::{Value, json};

use crate::{
    codes::{self, spent},
    history::{self, Entry},
    service::Svc,
    sessions::{self, Proof},
    users::{self, User},
};

/// Whether a recovery link still works, for the page it opens.
pub async fn can_recover(client: &impl GenericClient, token: &str) -> bool {
    codes::look(client, codes::RECOVERY, token).await.is_ok()
}

/// A new password for whoever has the mail. Everyone who was signed in is not any more, and other
/// links and codes for the account stop working.
///
/// A password that is not good enough does not use the link up.
pub async fn new_password(svc: &Svc, ctx: &Ctx, token: &str, password: &str) -> Result<Value> {
    let settings = svc.settings().await?;
    // a password that is not good enough does not use the link up
    let email = codes::look(&svc.app.db().await?, codes::RECOVERY, token)
        .await?
        .email
        .ok_or_else(spent)?;
    settings.password_policy.check(password, &email)?;
    let hash = svc.passwords.hash(password).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let id = codes::take(&tx, codes::RECOVERY, token)
        .await?
        .user_id
        .ok_or_else(spent)?;
    users::claim(&tx, &id).await?;
    if tx
        .execute(
            "UPDATE auth.users SET password = $2, password_changed_at = now(), \
                updated_at = now() WHERE id = $1 \
                AND lower(email) = $3 AND blocked_at IS NULL",
            &[&id, &hash, &email],
        )
        .await?
        == 0
    {
        return Err(spent());
    }
    codes::void(&tx, &id, Some(&email)).await?;
    let over = sessions::end_all(&tx, &id).await?;
    let user = User::by_id(&tx, &id).await?.ok_or_else(spent)?;
    history::note(
        &tx,
        ctx,
        true,
        Entry::of("password_changed", "recovery", &user),
    )
    .await?;
    Events::emit(
        &tx,
        "auth.user.updated",
        &json!({"user_id": id, "changed": ["password"]}),
        Some(&id),
        0,
    )
    .await?;
    svc.queue_mail(&tx, "password_changed", &email, json!({}))
        .await?;
    tx.commit().await?;
    drop(client);
    svc.ended(over).await?;
    svc.forgive("password", &email);
    svc.app.events.wake();
    svc.sign_in_whole(
        ctx,
        &user,
        Proof {
            method: "recovery",
            aal: "aal1",
            org: None,
        },
        "Your password was changed.",
    )
    .await
}
