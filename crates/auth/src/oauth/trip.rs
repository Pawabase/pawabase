//! Sending a browser to a provider.
//!
//! What a trip needs on the way back (PKCE's verifier, the nonce, the browser's cookie) is worked
//! out from its `state`, which only the browser and the provider see. The database holds the
//! state's hash, and the trip works once.

use axum::{
    http::header::{CACHE_CONTROL, REFERRER_POLICY, SET_COOKIE},
    response::{IntoResponse, Redirect, Response},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use kernel::{Ctx, Error, Result, crypto::sha256};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use url::Url;

use super::provider::{Provider, callback};
use crate::{codes, pages::hand_over, service::Svc};

/// What an app asks for when it sends someone here.
#[derive(Deserialize, Default)]
pub struct Start {
    pub redirect_to: Option<String>,
    pub link_token: Option<String>,
    pub code_challenge: Option<String>,
    pub code_challenge_method: Option<String>,
    pub response_type: Option<String>,
}

/// Where someone is sent from, and what they want back.
#[derive(Serialize, Deserialize, Default)]
pub struct Trip {
    pub provider: String,
    pub to: Option<String>,
    #[serde(default)]
    pub code: bool,
    pub challenge: Option<String>,
    pub session: Option<String>,
}

/// Each trip has a cookie of its own, so two tabs do not disturb each other.
pub fn cookie_name(state: &str) -> String {
    format!("pb_trip_{}", &sha256(state)[..12])
}

/// PKCE: what is shown at first of a word that is only told at the end.
pub fn challenge_of(verifier: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes()))
}

/// Sends a browser to a provider. `linking` is who adds the provider to their account, and in which
/// session.
pub async fn leave(
    svc: &Svc,
    ctx: &Ctx,
    provider: &str,
    sent: Start,
    linking: Option<(String, Option<String>)>,
) -> Result<Response> {
    svc.slow(ctx, "trip", 30)?;
    let to = svc
        .settings()
        .await?
        .redirect(sent.redirect_to.as_deref())?
        .ok_or_else(|| {
            Error::invalid(
                "Say where to come back to: redirect_to, or a site address in the settings.",
            )
            .code("redirect_needed")
        })?;
    let provider = Provider::load(svc, provider).await?.ok_or_else(|| {
        Error::not_found("This project has no such provider.").code("provider_not_found")
    })?;
    if let Some(challenge) = &sent.code_challenge
        && (challenge.len() != 43
            || sent.code_challenge_method.as_deref().unwrap_or("S256") != "S256")
    {
        return Err(Error::invalid("code_challenge must be an S256 one."));
    }
    let at = match provider.addresses(svc).await {
        Ok(at) => at,
        Err(error) => {
            tracing::warn!(provider = provider.name, error, "a provider cannot be used");
            return Ok(hand_over(&to, &json!({"error": "provider_unavailable"})));
        }
    };
    let state = kernel::crypto::word(32);
    let trip = Trip {
        provider: provider.name.clone(),
        to: Some(to),
        code: sent.code_challenge.is_some() || sent.response_type.as_deref() == Some("code"),
        challenge: sent.code_challenge,
        session: linking.as_ref().and_then(|l| l.1.clone()),
    };
    codes::put(
        &svc.app.db().await?,
        codes::OAUTH,
        Some(&sha256(&state)),
        linking.as_ref().map(|l| l.0.as_str()),
        None,
        &json!(trip),
    )
    .await?;
    let mut url = Url::parse(&at.authorize).map_err(Error::internal)?;
    let scopes = if provider.scopes.is_empty() {
        at.scopes.to_owned()
    } else {
        provider.scopes.join(" ")
    };
    url.query_pairs_mut()
        .append_pair("response_type", "code")
        .append_pair("client_id", &provider.client_id)
        .append_pair("redirect_uri", &callback(svc, &provider.name))
        .append_pair("scope", &scopes)
        .append_pair("state", &state)
        .append_pair("code_challenge", &challenge_of(&svc.derive("pkce", &state)))
        .append_pair("code_challenge_method", "S256");
    if at.jwks.is_some() {
        url.query_pairs_mut()
            .append_pair("nonce", &svc.derive("nonce", &state));
    }
    // Apple answers with a form from its own site, which a Lax cookie does not travel with
    let apple = provider.name == "apple";
    if apple {
        url.query_pairs_mut()
            .append_pair("response_mode", "form_post");
    }
    let cookie = format!(
        "{}={}; Path=/auth/v1/callback; Max-Age={}; HttpOnly; SameSite={}{}",
        cookie_name(&state),
        svc.derive("trip", &state),
        codes::lifetime(codes::OAUTH),
        if apple { "None" } else { "Lax" },
        if apple || svc.app.settings.public_url.starts_with("https:") {
            "; Secure"
        } else {
            ""
        }
    );
    Ok((
        [
            (SET_COOKIE, cookie),
            (CACHE_CONTROL, "no-store".into()),
            (REFERRER_POLICY, "no-referrer".into()),
        ],
        Redirect::to(url.as_str()),
    )
        .into_response())
}
