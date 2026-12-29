//! What an app needs to know before anyone has signed in.

use crate::engine::Json;
use ax1s_http::{IntoResponse, Response, get};
use std::sync::Arc;

use crate::engine::{App, Ctx, Open, Result};
use serde_json::{Value, json};

use crate::auth::{config, mail::must_confirm, service::Svc};

/// `GET /auth/v1/settings`: which ways to sign in are open, for a sign-in page.
#[get("/auth/v1/settings")]
pub async fn settings(svc: Svc, _: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let providers = config::providers(&svc.app.db).await?;
    let policy = &settings.password_policy;
    Ok(Json(json!({
        "signup_enabled": settings.signup_enabled,
        "email_verification_required": must_confirm(&svc, &settings),
        "password_enabled": settings.methods.password,
        "magic_link_enabled": settings.methods.magic_link,
        "email_code_enabled": settings.methods.email_code,
        "anonymous_enabled": settings.methods.anonymous,
        "passkeys_enabled": settings.methods.passkeys,
        "mfa_enabled": settings.mfa.enabled,
        "providers": providers,
        "password_policy": {
            "kind": if policy.upper || policy.lower || policy.digit || policy.symbol {
                "strict"
            } else {
                "basic"
            },
            "min_length": policy.min_length,
            "upper": policy.upper,
            "lower": policy.lower,
            "digit": policy.digit,
            "symbol": policy.symbol,
        },
        "signup_form": settings.signup_form.view(),
        "terms": settings.terms,
        "captcha": settings.captcha.public_view(),
    })))
}

/// `GET /auth/v1/token-keys/jwks`: the public keys our tokens are signed with, so other servers can
/// check them.
#[get("/auth/v1/token-keys/jwks")]
pub async fn jwks(app: Arc<App>, _: Open) -> Response {
    ([("cache-control", "public, max-age=300")], Json(app.keys().jwks())).into_response()
}
