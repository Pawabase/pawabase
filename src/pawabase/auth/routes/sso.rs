//! Which organization's own sign-in is for someone.

use ax1s_http::post;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    orgs::Home,
    service::{Body, Svc},
};
use crate::engine::{Ctx, Error, Json, Result};

/// An address, or an organization's slug.
#[derive(Deserialize)]
pub struct Lookup {
    email: Option<String>,
    organization: Option<String>,
}

/// `POST /auth/v1/sso/lookup`: where to send someone, asked from the email field of a sign-in form.
/// A 404 when there is none, so the form asks for a password.
#[post("/auth/v1/sso/lookup")]
pub async fn lookup(svc: Svc, ctx: Ctx, Body(sent): Body<Lookup>) -> Result<Json<Value>> {
    svc.slow(&ctx, "sso", 60)?;
    let db = &svc.app.db;
    let home = match (&sent.email, &sent.organization) {
        (Some(email), _) => Home::of(db, Some(email)).await?,
        (None, Some(slug)) => Home::named(db, slug).await?,
        _ => return Err(Error::invalid("Send an email or an organization.")),
    };
    let (home, name) = home
        .and_then(|home| home.sso.clone().map(|name| (home, name)))
        .ok_or_else(|| Error::not_found("Nobody signs in elsewhere there.").code("no_sso"))?;
    Ok(Json(json!({
        "connection": name,
        "type": "oidc",
        "organization": {"slug": home.org.slug, "name": home.org.name},
        "required": home.required,
        "url": format!("{}/auth/v1/authorize/{name}", svc.app.settings.public_url),
    })))
}
