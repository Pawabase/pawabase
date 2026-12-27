//! A new address for an account.

use crate::engine::{Ctx, Result, events::Events};
use ax1s_db::sql;
use serde_json::{Value, json};

use crate::auth::{
    codes::{self, spent},
    history::{self, Entry},
    service::Svc,
    users::User,
};

/// The new address is confirmed and replaces the old one. The old address is told, in case it was
/// not the owner who did this.
pub async fn changed(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    let db = &svc.app.db;
    let tx = db.begin().await?;
    let code = codes::take(&tx, codes::EMAIL_CHANGE, token).await?;
    let (id, email) = (code.user_id.ok_or_else(spent)?, code.email.ok_or_else(spent)?);
    let user = User::by_id(&tx, &id).await?.ok_or_else(spent)?;
    user.open()?;
    tx.run(sql!(
        "UPDATE auth.users SET email = {email}, email_verified_at = now(), \
            updated_at = now() WHERE id = {id}"
    ))
    .await
    .map_err(|e| if e.code_str() == "unique" { spent() } else { e.into() })?;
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
