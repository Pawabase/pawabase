//! Passkeys: what registering one and signing in with one share.
//!
//! A device keeps the key and who it is for, so signing in asks for no address, and says nothing
//! about who has an account.

use chrono::{DateTime, Utc};
use kernel::{Ctx, Error, Result};
use serde_json::{Value, json};
use tokio_postgres::Row;
use url::Url;
use webauthn_rs::prelude::{Webauthn, WebauthnBuilder};

use crate::{config::Settings, service::Svc, users::User};

/// How many one account may have.
pub const MOST: i64 = 20;

/// Passkeys belong to a domain: only pages there, of addresses an admin named, may use them.
pub fn webauthn(svc: &Svc, settings: &Settings) -> Result<Webauthn> {
    if !settings.methods.passkeys {
        return Err(Error::forbidden("Passkeys are turned off.").code("passkeys_disabled"));
    }
    let unusable = || {
        Error::conflict(
            "Passkeys need the project's site address, or passkey_domain, \
                in the settings.",
        )
        .code("passkeys_not_set_up")
    };
    let known: Vec<Url> = [&settings.site_url, &svc.app.settings.public_url]
        .into_iter()
        .chain(&settings.redirect_urls)
        .filter_map(|u| Url::parse(u).ok())
        .filter(|u| matches!(u.scheme(), "https" | "http"))
        .collect();
    let domain = if settings.passkey_domain.is_empty() {
        known
            .first()
            .and_then(Url::domain)
            .ok_or_else(unusable)?
            .to_owned()
    } else {
        settings.passkey_domain.to_ascii_lowercase()
    };
    let mut origins = known.iter().filter(|u| {
        u.domain().is_some_and(|host| {
            host == domain
                || host
                    .strip_suffix(&domain)
                    .is_some_and(|start| start.ends_with('.'))
        })
    });
    let mut builder = WebauthnBuilder::new(&domain, origins.next().ok_or_else(unusable)?)
        .map_err(|_| unusable())?
        .rp_name(&settings.project_name);
    for origin in origins {
        builder = builder.append_allowed_origin(origin);
    }
    builder.build().map_err(|_| unusable())
}

/// The answer to everything that is wrong with a passkey. What it is stays unsaid.
pub fn refused() -> Error {
    Error::invalid("That passkey could not be used.").code("invalid_passkey")
}

/// Whoever changes their passkeys: a full account, with its second step done.
pub async fn owner(svc: &Svc, ctx: &Ctx, client: &deadpool_postgres::Object) -> Result<User> {
    let user = svc.me(client, ctx).await?;
    svc.second_step(ctx, &user)?;
    if user.anonymous {
        return Err(Error::conflict("A guest makes a full account first.").code("anonymous"));
    }
    Ok(user)
}

/// What [`view`] needs, from `auth.passkeys`.
pub const COLUMNS: &str = "id, name, device_type, backed_up, transports, created_at, last_used_at";

/// As apps see it. The key itself is not in it.
pub fn view(row: &Row) -> Value {
    json!({
        "id": row.get::<_, String>(0),
        "name": row.get::<_, String>(1),
        "device_type": row.get::<_, String>(2),
        "backed_up": row.get::<_, bool>(3),
        "transports": row.get::<_, Vec<String>>(4),
        "created_at": row.get::<_, DateTime<Utc>>(5),
        "last_used_at": row.get::<_, Option<DateTime<Utc>>>(6),
    })
}
