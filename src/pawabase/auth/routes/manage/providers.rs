//! The providers people can sign in with. A secret is never shown.

use crate::engine::Json;
use crate::engine::{Admin, Error, Result, app::audit};
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Status, delete, get, put, routes};
use serde_json::{Map, Value, json};

use crate::auth::{
    oauth,
    routes::manage::list::listed,
    service::{Body, Svc, unprocessable},
};

/// What [`provider_view`] needs, from `auth.providers`.
const PROVIDER: &str = "name, client_id, sealed IS NOT NULL, enabled, scopes, options";

/// One provider, set up or not.
fn provider_view(svc: &Svc, name: &str, row: Option<&Record>) -> Value {
    let mut view = json!({
        "name": name,
        "client_id": "",
        "has_secret": false,
        "enabled": false,
        "scopes": [],
        "configured": row.is_some(),
        "callback_url": oauth::callback(svc, name),
    });
    if let Some(row) = row {
        for (key, value) in [
            ("client_id", json!(row.get::<_, String>(1))),
            ("has_secret", json!(row.get::<_, bool>(2))),
            ("enabled", json!(row.get::<_, bool>(3))),
            ("scopes", json!(row.get::<_, Vec<String>>(4))),
        ] {
            view[key] = value;
        }
        if let Value::Object(options) = row.get::<_, Value>(5) {
            for (key, value) in options {
                view[key] = value;
            }
        }
    }
    view
}

/// `GET /auth/v1/manage/providers`: the known ones, set up or not, and the project's own.
#[get("/auth/v1/manage/providers")]
pub async fn list_providers(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let rows = svc
        .app
        .db
        .all::<Record>(Sql::raw(format!(
            "SELECT {PROVIDER} FROM auth.providers ORDER BY name LIMIT 200"
        )))
        .await?;
    let find = |name: &str| rows.iter().find(|row| row.get::<_, String>(0) == name);
    let mut data: Vec<Value> =
        oauth::KNOWN.iter().map(|name| provider_view(&svc, name, find(name))).collect();
    data.extend(
        rows.iter()
            .filter(|row| !oauth::KNOWN.contains(&row.get::<_, String>(0).as_str()))
            .map(|row| provider_view(&svc, &row.get::<_, String>(0), Some(row))),
    );
    let total = data.len() as i64;
    Ok(listed(data, 1, total, total))
}

/// `PUT /auth/v1/manage/providers/{name}`: sets one up or changes it. A secret that is not sent
/// stays as it is: it is never shown, so nobody could send it back.
#[put("/auth/v1/manage/providers/{name}")]
pub async fn save_provider(
    svc: Svc,
    ctx: Admin,
    name: String,
    Body(said): Body<oauth::Said>,
) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let tx = db.begin().await?;
    let taken = sql!("SELECT 1 FROM auth.sso WHERE name = {name}");
    if tx.maybe::<Record>(taken).await?.is_some() {
        return Err(
            Error::conflict("An organization's own sign-in has that name.").code("already_exists")
        );
    }
    let old = tx
        .maybe::<Record>(Sql::numbered(
            format!("SELECT {PROVIDER}, sealed FROM auth.providers WHERE name = $1 FOR UPDATE"),
            &[&name],
        ))
        .await?;
    let mut options = match old.as_ref().map(|row| row.get::<_, Value>(5)) {
        Some(Value::Object(options)) => options,
        _ => Map::new(),
    };
    let issuer = options.get("issuer").cloned();
    // what a list shows can be sent back as it is
    for (key, value) in said.options {
        if !matches!(key.as_str(), "name" | "has_secret" | "configured" | "callback_url") {
            if value.is_null() {
                options.remove(&key);
            } else {
                options.insert(key, value);
            }
        }
    }
    let secret = said.client_secret.filter(|s| !s.is_empty());
    let options = oauth::check(
        &svc,
        &name,
        Value::Object(options),
        secret.is_some() || old.as_ref().is_some_and(|row| row.get(2)),
    )?;
    let client_id = said
        .client_id
        .map(|c| c.trim().to_owned())
        .or_else(|| old.as_ref().map(|row| row.get(1)))
        .filter(|c| !c.is_empty() && c.len() <= 500)
        .ok_or_else(|| unprocessable("client_id is needed."))?;
    // someone else's "person 42" is another person
    if issuer.is_some_and(|i| Some(i) != options.issuer.as_deref().map(|i| json!(i)))
        && tx
            .maybe::<Record>(sql!("SELECT 1 FROM auth.identities WHERE provider = {name} LIMIT 1"))
            .await?
            .is_some()
    {
        return Err(Error::conflict(
            "People sign in with this provider already: add another one, \
                with another name, for a new issuer.",
        )
        .code("provider_in_use"));
    }
    let scopes = said.scopes.or_else(|| old.as_ref().map(|row| row.get(4))).unwrap_or_default();
    if scopes.len() > 50
        || scopes.iter().any(|s| s.is_empty() || s.len() > 200 || s.contains(char::is_whitespace))
    {
        return Err(unprocessable("scopes is a list of words."));
    }
    let sealed = secret
        .map(|s| svc.app.seal.seal(&format!("provider {name}"), s.as_bytes()))
        .or_else(|| old.as_ref().and_then(|row| row.get(6)));
    let row = tx
        .one::<Record>(Sql::numbered(
            format!(
                "INSERT INTO auth.providers (name, client_id, sealed, enabled, scopes, \
                    options) VALUES ($1, $2, $3, $4, $5, $6) \
                    ON CONFLICT (name) DO UPDATE SET client_id = excluded.client_id, \
                    sealed = excluded.sealed, enabled = excluded.enabled, \
                    scopes = excluded.scopes, options = excluded.options, updated_at = now() \
                    RETURNING {PROVIDER}"
            ),
            &[
                &name,
                &client_id,
                &sealed,
                &said.enabled.or_else(|| old.as_ref().map(|row| row.get(3))).unwrap_or(true),
                &scopes,
                &json!(options),
            ],
        ))
        .await?;
    audit(
        &tx,
        &ctx,
        "provider.saved",
        &name,
        json!({
            "client_id": client_id,
            "enabled": row.get::<_, bool>(3),
            "options": options,
        }),
    )
    .await?;
    tx.commit().await?;
    Ok(Json(provider_view(&svc, &name, Some(&row))))
}

/// `DELETE /auth/v1/manage/providers/{name}`: removes one.
#[delete("/auth/v1/manage/providers/{name}")]
pub async fn delete_provider(svc: Svc, ctx: Admin, name: String) -> Result<Status> {
    let db = &svc.app.db;
    let tx = db.begin().await?;
    if tx.run(sql!("DELETE FROM auth.providers WHERE name = {name}")).await? == 0 {
        return Err(Error::not_found("This project has no such provider."));
    }
    audit(&tx, &ctx, "provider.deleted", &name, json!({})).await?;
    tx.commit().await?;
    Ok(Status::NO_CONTENT)
}
