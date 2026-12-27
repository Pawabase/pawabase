//! The emails: reading, changing and trying them.

use crate::engine::Json;
use crate::engine::{Admin, Error, Result, app::audit};
use ax1s_http::{Status, delete, get, post, put, routes};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    routes::manage::list::listed,
    service::{Body, Svc},
    templates::{self, Template},
    users,
};

/// `GET /auth/v1/manage/templates`: all of them, changed or not.
#[get("/auth/v1/manage/templates")]
pub async fn list_templates(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let mut data = Vec::new();
    for name in templates::names() {
        data.push(templates::view(&client, name).await?);
    }
    let total = data.len() as i64;
    Ok(listed(data, 1, total, total))
}

/// `GET /auth/v1/manage/templates/{name}`: one of them.
#[get("/auth/v1/manage/templates/{name}")]
pub async fn read_template(svc: Svc, _: Admin, name: String) -> Result<Json<Value>> {
    templates::view(&svc.app.db().await?, &name).await.map(Json)
}

/// `PUT /auth/v1/manage/templates/{name}`: keeps one's own version.
#[put("/auth/v1/manage/templates/{name}")]
pub async fn save_template(
    svc: Svc,
    ctx: Admin,
    name: String,
    Body(template): Body<Template>,
) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    templates::save(&client, &name, &template).await?;
    audit(&client, &ctx, "email_template.saved", &name, json!({"subject": template.subject}))
        .await?;
    templates::view(&client, &name).await.map(Json)
}

/// `DELETE /auth/v1/manage/templates/{name}`: goes back to ours.
#[delete("/auth/v1/manage/templates/{name}")]
pub async fn reset_template(svc: Svc, ctx: Admin, name: String) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    templates::forget(&client, &name).await?;
    audit(&client, &ctx, "email_template.reset", &name, json!({})).await?;
    templates::view(&client, &name).await.map(Json)
}

/// Where to send it.
#[derive(Deserialize)]
pub struct Test {
    to: String,
}

/// `POST /auth/v1/manage/email/test`: sends a test right away, so whoever sets email up hears what
/// is wrong with it.
#[post("/auth/v1/manage/email/test")]
pub async fn test_email(svc: Svc, ctx: Admin, Body(test): Body<Test>) -> Result<Json<Value>> {
    let to = users::email(&test.to)?;
    if !svc.app.can_mail() {
        return Err(Error::conflict(
            "There is no mail provider yet. Set one up in Mail, under Delivery.",
        )
        .code("email_not_set_up"));
    }
    let letter = svc
        .write(&to, &json!({"what": "test"}))
        .await?
        .ok_or_else(|| Error::internal("no test email"))?;
    svc.app
        .mail(&to, letter.sealed(&crate::engine::id()))
        .await
        .map_err(|(error, _)| Error::new(Status::BAD_GATEWAY, "email_failed", error))?;
    audit(&svc.app.db().await?, &ctx, "email.tested", &to, json!({})).await?;
    Ok(Json(json!({"sent": true})))
}
