//! What Studio needs before it can show a page: how it is run, signing in, and what this project is.

use std::sync::Arc;

use axum::Json;
use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use kernel::{Admin, App, Error, Open, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::text;

/// The project's name as people see it. A project without one is called Pawabase.
async fn name(app: &App) -> Result<String> {
    Ok(app
        .setting("project")
        .await?
        .map(|p| text(&p, "name").to_owned())
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| "Pawabase".into()))
}
/// An address of this server as the browser that asked knows it.
fn origin(app: &App) -> String {
    app.settings.public_url.clone()
}
/// `GET /config.json`: read by the pages before anyone signed in, so it says nothing that is not public.
pub async fn config(State(app): State<Arc<App>>) -> Result<Json<Value>> {
    Ok(Json(
        json!({"mode": "self-hosted", "project": name(&app).await?, "apiUrl": origin(&app)}),
    ))
}
/// What the sign-in page sends. Its form has only a password; other programs may say whose it is.
#[derive(Deserialize)]
pub struct SignIn {
    pub password: String,
    #[serde(default)]
    pub email: Option<String>,
}
/// Studio asks for a password alone: it is the admin's whose it is.
pub async fn sign_in(
    State(app): State<Arc<App>>,
    ctx: Open,
    Json(sent): Json<SignIn>,
) -> Result<Response> {
    let emails: Vec<String> = match sent.email {
        Some(email) => vec![email],
        None => app
            .db()
            .await?
            .query(
                "SELECT email FROM auth.admins ORDER BY created_at LIMIT 5",
                &[],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect(),
    };
    if emails.is_empty() {
        return Ok((
            StatusCode::CONFLICT,
            Json(json!({
                "error": "no_admin",
                "message": "Nobody can use Studio yet. Set ADMIN_EMAIL and \
                         ADMIN_PASSWORD, and start the server again."
            })),
        )
            .into_response());
    }
    let studio = Studio {
        app: app.clone(),
        ctx: ctx.0,
    };
    let mut last = None;
    for email in emails {
        match studio
            .ask(
                "POST",
                "/auth/v1/studio/token",
                Some(json!({"email": email, "password": sent.password})),
            )
            .await
        {
            Ok(made) => {
                return Ok(Json(json!({
                    "token": made["access_token"],
                    "expires_in": made["expires_in"],
                    "api_url": origin(&app),
                    "project": {"name": name(&app).await?},
                    "admin": made["admin"]
                }))
                .into_response());
            }
            Err(error) => {
                let stop = error.status == StatusCode::TOO_MANY_REQUESTS;
                last = Some(error);
                if stop {
                    break;
                }
            }
        }
    }
    let slow = last.is_some_and(|e| e.status == StatusCode::TOO_MANY_REQUESTS);
    Ok(if slow {
        (
            StatusCode::TOO_MANY_REQUESTS,
            Json(json!({"error": "slow_down", "message": "Too many tries. Wait a minute."})),
        )
    } else {
        (
            StatusCode::UNAUTHORIZED,
            Json(json!({"error": "wrong_password", "message": "That password is not right."})),
        )
    }
    .into_response())
}

/// What Studio is told about the project it is in. There is one project on this server and no plan, so those answers are fixed.
pub async fn session(studio: &Studio) -> Result<Value> {
    let name = name(&studio.app).await?;
    Ok(json!({
        "runtime": {
            "name": name,
            "app_env": "production",
            "project": {
                "id": "local",
                "name": name,
                "slug": "local",
                "status": "active",
                "limits": {}
            }
        },
        "engine": {"engine": "postgres", "needs_postgres": [], "off": []},
        "plan": null,
        "confined": true,
        "runtime_name": name,
        "gateway_url": origin(&studio.app)
    }))
}

/// `GET /studio/session`.
pub async fn session_route(State(app): State<Arc<App>>, ctx: Admin) -> Result<Json<Value>> {
    Ok(Json(session(&Studio { app, ctx: ctx.0 }).await?))
}
/// `GET /studio/realtime/ticket`: what the browser opens its live connection with.
pub async fn ticket(ctx: Admin, headers: HeaderMap) -> Result<Json<Value>> {
    // Studio's token is what opens its socket too
    let token = headers
        .get("apikey")
        .and_then(|v| v.to_str().ok())
        .ok_or_else(|| Error::unauthorized("Sign in first."))?;
    let _ = ctx;
    Ok(Json(json!({"ticket": token})))
}
