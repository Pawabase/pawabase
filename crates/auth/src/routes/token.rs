//! Getting tokens, and giving them back.

use axum::{Json, extract::Query};
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    history::{self, Entry},
    mfa,
    passwords::by_password,
    service::{Body, Svc, unprocessable},
    sessions::{self, Proof},
};

/// What each kind of grant needs.
#[derive(Deserialize)]
pub struct Token {
    grant_type: Option<String>,
    email: Option<String>,
    password: Option<String>,
    refresh_token: Option<String>,
    mfa_token: Option<String>,
    code: Option<String>,
    #[serde(default, deserialize_with = "crate::service::sent")]
    org: Option<Option<String>>,
}

/// The kind may be in the address instead of the body.
#[derive(Deserialize)]
pub struct Grant {
    grant_type: Option<String>,
}

/// `POST /auth/v1/token`: a session for a password, for the second step, or for a refresh token.
pub async fn token(
    svc: Svc,
    ctx: Ctx,
    Query(query): Query<Grant>,
    Body(sent): Body<Token>,
) -> Result<Json<Value>> {
    let grant = query
        .grant_type
        .or(sent.grant_type)
        .unwrap_or_else(|| "password".into());
    let needed = |field: Option<String>, name: &str| {
        field
            .filter(|f| !f.is_empty())
            .ok_or_else(|| Error::invalid(format!("{name} is needed.")))
    };
    match grant.as_str() {
        "refresh_token" => {
            svc.slow(&ctx, "refresh", 120)?;
            let org = sent.org.as_ref().map(|o| o.as_deref());
            svc.refresh(&ctx, &needed(sent.refresh_token, "refresh_token")?, org)
                .await
                .map(Json)
        }
        "mfa" => {
            svc.slow(&ctx, "signin", 30)?;
            mfa::finish(
                &svc,
                &ctx,
                &needed(sent.mfa_token, "mfa_token")?,
                &needed(sent.code, "code")?,
                sent.org.flatten(),
            )
            .await
            .map(Json)
        }
        "password" => {
            svc.slow(&ctx, "signin", 30)?;
            let user = by_password(
                &svc,
                &ctx,
                &needed(sent.email, "email")?,
                &needed(sent.password, "password")?,
            )
            .await?;
            svc.sign_in(
                &ctx,
                &user,
                Proof {
                    method: "password",
                    aal: "aal1",
                    org: sent.org.as_ref().and_then(|o| o.as_deref()),
                },
            )
            .await
            .map(Json)
        }
        _ => Err(
            Error::invalid("grant_type is password, refresh_token or mfa.")
                .code("unsupported_grant_type"),
        ),
    }
}

/// Which sessions end.
#[derive(Deserialize)]
pub struct LogOut {
    scope: Option<String>,
}

/// `POST /auth/v1/logout`: ends this session (`local`), all the others (`others`) or all of them
/// (`global`).
pub async fn log_out(svc: Svc, ctx: Ctx, Body(sent): Body<LogOut>) -> Result<Json<Value>> {
    let caller = ctx.user()?;
    let scope = sent.scope.as_deref().unwrap_or("local");
    let client = svc.app.db().await?;
    let over = match scope {
        "local" => {
            sessions::end(
                &client,
                "user_id = $1 AND id = $2",
                &[&caller.id, &caller.session],
            )
            .await?
        }
        "others" => {
            sessions::end(
                &client,
                "user_id = $1 AND id <> $2",
                &[&caller.id, &caller.session],
            )
            .await?
        }
        "global" => sessions::end_all(&client, &caller.id).await?,
        _ => return Err(unprocessable("scope is local, others or global.")),
    };
    history::note(
        &client,
        &ctx,
        true,
        Entry {
            kind: "sign_out",
            method: scope,
            user: Some(&caller.id),
            email: caller.email.as_deref(),
            reason: None,
        },
    )
    .await?;
    drop(client);
    svc.ended(over).await?;
    Ok(Json(json!({"signed_out": true, "scope": scope})))
}
