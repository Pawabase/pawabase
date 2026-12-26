//! A new address for an account.

use kernel::{Ctx, Result, events::Events};
use serde_json::{Value, json};

use crate::{
    codes::{self, spent},
    history::{self, Entry},
    service::Svc,
    users::User,
};

/// The new address is confirmed and replaces the old one. The old address is told, in case it was
/// not the owner who did this.
pub async fn changed(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let code = codes::take(&tx, codes::EMAIL_CHANGE, token).await?;
    let (id, email) = (
        code.user_id.ok_or_else(spent)?,
        code.email.ok_or_else(spent)?,
    );
    let user = User::by_id(&tx, &id).await?.ok_or_else(spent)?;
    user.open()?;
    tx.execute(
        "UPDATE auth.users SET email = $2, email_verified_at = now(), \
            updated_at = now() WHERE id = $1",
        &[&id, &email],
    )
    .await
    .map_err(|e| {
        if e.code().is_some_and(|c| c.code() == "23505") {
            spent()
        } else {
            e.into()
        }
    })?;
    // what was sent to the old address does not open the account any more
    codes::void(&tx, &id, user.email.as_deref()).await?;
    history::note(&tx, ctx, true, Entry::of("email_changed", "account", &user)).await?;
    Events::emit(
        &tx,
        "auth.user.updated",
        &json!({"user_id": id, "changed": ["email"]}),
        Some(&id),
        0,
    )
    .await?;
    if let Some(old) = &user.email {
        svc.queue_mail(&tx, "email_changed", old, json!({})).await?;
    }
    tx.commit().await?;
    svc.app.events.wake();
    Ok(json!({"email": email, "changed": true}))
}
