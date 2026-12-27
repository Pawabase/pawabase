//! The project's name, and the websites that may call it from a browser.

use ax1s_http::{get, patch};
use crate::engine::{Json};
use std::sync::Arc;

use crate::engine::{Admin, App, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::server::http::origins::{Origins, project};

const MOST_ORIGINS: usize = 100;
const LONGEST_NAME: usize = 100;

/// What may be changed. Whatever is left out stays as it is.
#[derive(Deserialize)]
pub struct Change {
    name: Option<String>,
    allowed_origins: Option<Vec<String>>,
}

/// `GET /control/v1/settings`
#[get("/control/v1/settings")]
pub async fn show(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    let project = project(&app).await?;
    Ok(Json(json!({
        "name": project.name,
        "allowed_origins": project.allowed_origins,
        "public_url": app.settings.public_url,
    })))
}

/// `PATCH /control/v1/settings`: takes effect at once, on every server of the project.
#[patch("/control/v1/settings")]
pub async fn change(app: Arc<App>, ctx: Admin, Json(body): Json<Change>) -> Result<Json<Value>> {
    let mut project = project(&app).await?;
    if let Some(name) = body.name {
        project.name = name.trim().chars().take(LONGEST_NAME).collect();
    }
    if let Some(origins) = body.allowed_origins {
        project.allowed_origins = clean(&origins)?;
    }
    let saved = serde_json::to_value(&project).map_err(Error::internal)?;
    app.set_setting("project", &saved).await?;
    // This server reads them now; `tell` reaches the others.
    if let Some(origins) = app.shared::<Origins>() {
        origins.read(&app).await?;
    }
    app.tell("project").await?;
    audit(&app.db().await?, &ctx, "settings.changed", "project", saved).await?;
    show(State(app), ctx).await
}

/// Tidies the addresses, and refuses what a browser would never send as an origin.
fn clean(origins: &[String]) -> Result<Vec<String>> {
    if origins.len() > MOST_ORIGINS {
        return Err(Error::invalid("At most 100 websites."));
    }
    let cleaned: Vec<String> = origins
        .iter()
        .map(|origin| origin.trim().trim_end_matches('/').to_owned())
        .filter(|origin| !origin.is_empty())
        .collect();
    let wrong = cleaned.iter().find(|origin| {
        let has_scheme = origin.starts_with("https://") || origin.starts_with("http://");
        // More slashes than the two of `https://` is a page, not a website.
        *origin != "*" && !has_scheme || origin.matches('/').count() > 2
    });
    if let Some(wrong) = wrong {
        return Err(Error::invalid(format!(
            "\"{wrong}\" is not a website's address, such as https://example.com."
        )));
    }
    Ok(cleaned)
}
