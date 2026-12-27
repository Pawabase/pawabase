//! `/webhooks/v1/manage/incoming`: the addresses other services send to.

use crate::engine::Json;
use ax1s_http::{Query, Status, delete, get, patch, post};
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::{Admin, App, Error, Result};
use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};

use crate::functions::names;
use crate::functions::state::of;
use crate::functions::store::page::{Filters, Page};
use crate::functions::store::sources::{find_source, kind_word, read_kind, source_row};
use crate::functions::webhooks::verify::Kind;
use crate::functions::webhooks::verify::Options;

/// What an address is made from.
#[derive(Deserialize)]
pub struct New {
    pub name: String,
    #[serde(default)]
    pub options: Options,
    pub enabled: Option<bool>,
    pub kind: Kind,
    pub secret: Option<String>,
    pub function: Option<String>,
}
/// What can be changed. What is left out stays as it is.
#[derive(Deserialize)]
pub struct Change {
    pub options: Option<Options>,
    pub enabled: Option<bool>,
    pub kind: Option<Kind>,
    pub secret: Option<String>,
    #[serde(default, deserialize_with = "said")]
    pub function: Option<Option<String>>,
}
/// Tells `null`, which takes the function away, from a field that was left out.
fn said<'de, D: Deserializer<'de>>(
    from: D,
) -> std::result::Result<Option<Option<String>>, D::Error> {
    Option::deserialize(from).map(Some)
}
/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Asked {
    pub q: Option<String>,
}
/// `GET …/incoming`: a page of them.
#[get("/webhooks/v1/manage/incoming")]
pub async fn list(
    app: Arc<App>,
    _: Admin,
    Query(page): Query<Page>,
    Query(asked): Query<Asked>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN s.name) > 0", asked.q);
    Ok(Json(
        page.of(
            &app.db().await?,
            &format!("SELECT s.name, {} AS row FROM fn.sources s WHERE {{}}", source_row(&app)),
            "name",
            &filters,
        )
        .await?,
    ))
}

/// `POST …/incoming`: adds an address.
#[post("/webhooks/v1/manage/incoming")]
pub async fn create(
    app: Arc<App>,
    ctx: Admin,
    Json(new): Json<New>,
) -> Result<(Status, Json<Value>)> {
    names::name(&new.name)?;
    let secret = new.secret.map(|s| s.trim().to_owned()).filter(|s| !s.is_empty());
    let function = new.function.filter(|f| !f.is_empty());
    new.options.check(new.kind)?;
    ensure_usable(&app, new.kind, secret.is_some(), function.as_deref()).await?;
    let client = app.db().await?;
    let sealed = secret.map(|s| app.seal.seal("incoming webhook", s.as_bytes()));
    let made = client
        .execute(
            "INSERT INTO fn.sources (name, kind, sealed, function, \
             options, enabled) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING",
            &[
                &new.name,
                &kind_word(new.kind),
                &sealed,
                &function,
                &json!(new.options),
                &new.enabled.unwrap_or(true),
            ],
        )
        .await?;
    if made == 0 {
        return Err(
            Error::conflict(format!("The name {} is taken.", new.name)).code("already_exists")
        );
    }
    audit(
        &client,
        &ctx,
        "incoming_webhook.created",
        &new.name,
        json!({"kind": new.kind, "function": function}),
    )
    .await?;
    Ok((Status::CREATED, Json(find_source(&app, &new.name).await?)))
}

/// `GET …/incoming/{name}`.
#[get("/webhooks/v1/manage/incoming/{name}")]
pub async fn show(app: Arc<App>, _: Admin, name: String) -> Result<Json<Value>> {
    Ok(Json(find_source(&app, &name).await?))
}
/// `PATCH …/incoming/{name}`: a secret that is not sent stays the one it was.
#[patch("/webhooks/v1/manage/incoming/{name}")]
pub async fn change(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    Json(new): Json<Change>,
) -> Result<Json<Value>> {
    let before = find_source(&app, &name).await?;
    let kind = match new.kind {
        Some(kind) => kind,
        None => read_kind(before["kind"].as_str().unwrap_or_default().into())?,
    };
    let secret = new.secret.map(|s| s.trim().to_owned()).filter(|s| !s.is_empty());
    let function = match &new.function {
        Some(function) => function.clone().filter(|f| !f.is_empty()),
        None => before["function"].as_str().map(Into::into),
    };
    ensure_usable(
        &app,
        kind,
        secret.is_some() || before["has_secret"] == true,
        new.function.as_ref().and(function.as_deref()),
    )
    .await?;
    let options = new
        .options
        .unwrap_or_else(|| serde_json::from_value(before["options"].clone()).unwrap_or_default());
    options.check(kind)?;
    let client = app.db().await?;
    let sealed = secret.map(|s| app.seal.seal("incoming webhook", s.as_bytes()));
    client
        .execute(
            "UPDATE fn.sources SET kind = $2, sealed = coalesce($3, \
             sealed), function = $4, options = $5, enabled = coalesce($6, enabled) WHERE name \
             = $1",
            &[&name, &kind_word(kind), &sealed, &function, &json!(options), &new.enabled],
        )
        .await?;
    audit(
        &client,
        &ctx,
        "incoming_webhook.changed",
        &name,
        json!({"kind": kind, "function": function, "new_secret": sealed.is_some()}),
    )
    .await?;
    Ok(Json(find_source(&app, &name).await?))
}

/// `DELETE …/incoming/{name}`: also cancels the runs its messages still wait for.
#[delete("/webhooks/v1/manage/incoming/{name}")]
pub async fn remove(app: Arc<App>, ctx: Admin, name: String) -> Result<Status> {
    find_source(&app, &name).await?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.execute(
        "UPDATE pb.jobs j SET state = 'cancelled', finished_at = \
             now() FROM fn.received r WHERE r.source = $1 AND r.job = j.id AND j.state = \
             'waiting'",
        &[&name],
    )
    .await?;
    tx.execute("DELETE FROM fn.sources WHERE name = $1", &[&name]).await?;
    audit(&tx, &ctx, "incoming_webhook.deleted", &name, json!({})).await?;
    tx.commit().await?;
    Ok(Status::NO_CONTENT)
}

/// Refuses an address that could not check its messages, or whose function is not there.
async fn ensure_usable(
    app: &App,
    kind: Kind,
    has_secret: bool,
    function: Option<&str>,
) -> Result<()> {
    if kind != Kind::None && !has_secret {
        return Err(Error::invalid("Give the secret the sender signs with.").code("secret_needed"));
    }
    if let Some(function) = function {
        of(app)?.find(app, function).await?;
    }
    Ok(())
}
