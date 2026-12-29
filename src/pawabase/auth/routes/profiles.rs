//! Tokens for other services.

use ax1s_http::post;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    orgs::{Access, Which},
    profiles::{claims, facts},
    service::{Body, Svc},
};
use crate::engine::{Ctx, Error, Json, Result};

/// Which profile.
#[derive(Deserialize)]
pub struct Issue {
    profile: String,
}

/// `POST /auth/v1/token-profiles/issue`: a token for another service, for whoever is signed in.
#[post("/auth/v1/token-profiles/issue")]
pub async fn issue(svc: Svc, ctx: Ctx, Body(sent): Body<Issue>) -> Result<Json<Value>> {
    svc.slow(&ctx, "token", 60)?;
    let settings = svc.settings().await?;
    let user = svc.me(&svc.app.db, &ctx).await?;
    let caller = ctx.user()?;
    let profile =
        settings.token_profiles.iter().find(|p| p.name == sent.profile && p.enabled).ok_or_else(
            || Error::not_found("There is no such token profile.").code("profile_not_found"),
        )?;
    if profile.require_mfa && caller.aal != "aal2" {
        return Err(Error::forbidden("Confirm your second step first.").code("mfa_needed"));
    }
    // as it is now, not as the token they came with says
    let org = match &caller.org {
        Some(org) => {
            Access::find(&svc.app.db, &settings.orgs, Which::Slug(&org.slug), &user.id).await?
        }
        None => None,
    };
    if let Some(org) = &org {
        org.usable(&caller.aal)?;
    } else if profile.require_org {
        return Err(Error::forbidden("Sign in to an organization first.").code("org_needed"));
    }
    let claims = claims(
        profile,
        &facts(&user, org.as_ref(), &caller.aal),
        &svc.app.settings.public_url,
        &user.id,
        &caller.session,
    )?;
    Ok(Json(json!({
        "token": svc.app.keys().sign(&claims),
        "token_type": "bearer",
        "expires_in": profile.ttl,
        "expires_at": claims["exp"],
        "audience": profile.audience,
    })))
}
