//! Showing an admin what a token for another service would say.

use ax1s_http::post;
use serde::Deserialize;
use serde_json::{Value, json};

use super::users::nobody;
use crate::auth::{
    orgs::{Access, Which},
    profiles::{TokenProfile, claims, facts},
    service::{Body, Svc, unprocessable},
    users::User,
};
use crate::engine::{Admin, Error, Json, Result};

/// A profile that may not be saved yet, and whom to try it on.
#[derive(Deserialize)]
pub struct Preview {
    profile: TokenProfile,
    user_id: String,
    org: Option<String>,
}

/// `POST /auth/v1/manage/token-profiles/preview`: the claims somebody would get. Nothing is signed.
#[post("/auth/v1/manage/token-profiles/preview")]
pub async fn preview(svc: Svc, _: Admin, Body(sent): Body<Preview>) -> Result<Json<Value>> {
    if let Some(problem) = sent.profile.problem() {
        return Err(unprocessable(format!("{problem}.")));
    }
    let settings = svc.settings().await?;
    let user = User::by_id(&svc.app.db, &sent.user_id).await?.ok_or_else(nobody)?;
    let org = match sent.org.as_deref().filter(|o| !o.is_empty()) {
        Some(slug) => Some(
            Access::find(&svc.app.db, &settings.orgs, Which::Slug(slug), &user.id)
                .await?
                .ok_or_else(|| Error::not_found("They are not in that organization."))?,
        ),
        None => None,
    };
    let claims = claims(
        &sent.profile,
        &facts(&user, org.as_ref(), "aal1"),
        &svc.app.settings.public_url,
        &user.id,
        "preview",
    )?;
    Ok(Json(json!({
        "claims": claims,
        "signing": svc.app.keys().jwks(),
        "notes": [
            "Only a preview: no token was made.",
            "The session and the second step are those of the real sign-in.",
        ],
    })))
}
