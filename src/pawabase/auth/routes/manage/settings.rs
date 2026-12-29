//! The settings, for Studio.

use crate::engine::Json;
use crate::engine::{Admin, Result, app::audit};
use ax1s_http::{get, patch};
use serde_json::{Value, json};

use crate::auth::{
    captcha::{MASKED, seal_secret},
    config,
    service::{Body, Svc},
};

/// The settings, with two things Studio says but cannot set.
fn settings_view(svc: &Svc, settings: &config::Settings) -> Value {
    let mut view = json!(settings);
    // for Studio to say, not to set
    view["captcha"] = settings.captcha.admin_view();
    view["email_ready"] = json!(svc.app.can_mail());
    view["public_url"] = json!(svc.app.settings.public_url);
    view
}

/// `GET /auth/v1/manage/settings`: the settings in force.
#[get("/auth/v1/manage/settings")]
pub async fn read_settings(svc: Svc, _: Admin) -> Result<Json<Value>> {
    Ok(Json(settings_view(&svc, &*svc.settings().await?)))
}

/// `PATCH /auth/v1/manage/settings`: changes the fields that are sent. A null puts one back to how
/// it was at first.
#[patch("/auth/v1/manage/settings")]
pub async fn change_settings(
    svc: Svc,
    ctx: Admin,
    Body(mut change): Body<Value>,
) -> Result<Json<Value>> {
    if let Some(change) = change.as_object_mut() {
        change.remove("email_ready");
        change.remove("public_url");
    }
    seal_secret(&svc, &mut change)?;
    let settings = svc.change_settings(&change).await?;
    if let Some(sealed) = change.pointer_mut("/captcha/sealed_key") {
        *sealed = MASKED.into();
    }
    audit(&svc.app.db, &ctx, "auth_settings.changed", "", change).await?;
    Ok(Json(settings_view(&svc, &settings)))
}
