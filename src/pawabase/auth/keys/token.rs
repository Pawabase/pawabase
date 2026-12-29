//! A machine's id and key, traded for a token: the `client_credentials` grant of OAuth.

use serde_json::{Value, json};

use super::{machine, scopes::narrow};
use crate::auth::service::Svc;
use crate::engine::{Ctx, Error, Result, access::MACHINE, crypto::sha256, keys::issue};

/// The longest a machine's token may live, in seconds.
pub const LONGEST_TOKEN: i64 = 3600;

/// Whoever sent something wrong is not told what.
fn refused() -> Error {
    Error::unauthorized("The client id or its key is not right.").code("invalid_client")
}

/// A token for a machine. `scope` asks for some of its permissions, never for more.
pub async fn client_credentials(
    svc: &Svc,
    ctx: &Ctx,
    id: &str,
    key: &str,
    scope: Option<&str>,
) -> Result<Value> {
    if !key.starts_with(MACHINE) {
        return Err(refused());
    }
    let settings = svc.settings().await?;
    let (mut caller, of) = svc
        .caller_of_key(&sha256(key), &ctx.ip)
        .await
        .map_err(|e| if e.code == "invalid_api_key" { refused() } else { e })?;
    if of.as_deref() != Some(id) {
        return Err(refused());
    }
    let wanted: Vec<String> =
        scope.unwrap_or_default().split_whitespace().map(str::to_owned).collect();
    if !wanted.is_empty() {
        caller.permissions = narrow(&caller.permissions, &wanted);
        caller.roles.clear();
        if let Some(org) = &mut caller.org {
            org.permissions = narrow(&org.permissions, &wanted);
            org.role.clear();
        }
    }
    let machine = machine(&svc.app.db, id).await?;
    let seconds = settings.machines.token_minutes * 60;
    let token = svc.app.keys().sign(&issue(&caller, &svc.app.settings.public_url, seconds));
    Ok(json!({
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": seconds,
        "scope": caller.permissions.join(" "),
        "machine": {"id": machine.id, "name": machine.name, "kind": machine.kind},
    }))
}
