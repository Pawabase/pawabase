//! API keys: what opens the project to a program.
//!
//! A secret key is shown once, in the answer that made it: only its checksum is kept. A publishable one is no secret and can be read again.

use chrono::{DateTime, Utc};
use kernel::app::Changed;
use kernel::keys::Keys;
use kernel::{Error, Result, scopes};
use serde_json::{Value, json};

use crate::answer::{Answer, nothing};
use crate::client::Studio;
use crate::project::words;
use crate::request::text;

/// A key in the list. `value` is there for a publishable one only.
const KEY: &str = "jsonb_build_object('id', id, 'name', name, 'role', kind, \
             'prefix', left(shown, 12), 'value', CASE WHEN kind = 'publishable' THEN shown \
             END, 'key', CASE WHEN kind = 'publishable' THEN shown END, 'active', (revoked_at \
             IS NULL OR revoked_at > now()) AND (expires_at IS NULL OR expires_at > now()),
    'scopes', scopes, 'allowed_ips', allowed_ips, 'allowed_routes', allowed_routes, \
             'expires_at', expires_at, 'revoked_at', revoked_at, 'last_used_at', last_used_at, \
             'use_count', use_count, 'created_by', created_by, 'created_at', created_at)";
/// A time a page sent. None is one that never comes.
fn time(v: &Value) -> Result<Option<DateTime<Utc>>> {
    match v.as_str().filter(|t| !t.is_empty()) {
        None => Ok(None),
        Some(t) => t
            .parse()
            .map(Some)
            .map_err(|_| Error::invalid("expires_at is a time such as 2026-01-31T12:00:00Z.")),
    }
}
/// One key, by its id.
async fn find(studio: &Studio, id: &str) -> Result<Value> {
    studio
        .row(
            &format!("SELECT {KEY} FROM pb.api_keys WHERE id = $1"),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such key."))
}

/// `/studio/api/platform/keys…`.
pub async fn keys(studio: &Studio, method: &str, parts: &[&str], body: Value) -> Result<Answer> {
    Ok(match (method, parts) {
        ("GET", []) => list(studio).await?,
        ("POST", []) => create(studio, body).await?,
        ("POST", [id, "rotate"]) => rotate(studio, id, body).await?,
        ("POST", [id, "revoke"]) | ("DELETE", [id]) => revoke(studio, id).await?,
        _ => return Err(nothing()),
    }
    .into())
}

/// The newest keys, those that do not work any more among them.
pub async fn list(studio: &Studio) -> Result<Value> {
    Ok(json!({
        "data": studio
            .rows(
                &format!("SELECT {KEY} FROM pb.api_keys ORDER BY created_at DESC LIMIT 500"),
                &[],
            )
            .await?
    }))
}

/// Makes a key with what it may do.
pub async fn create(studio: &Studio, body: Value) -> Result<Value> {
    let (name, kind) = (text(&body, "name").trim(), text(&body, "role"));
    if name.is_empty() || name.chars().count() > 100 {
        return Err(Error::invalid("A key needs a name of up to 100 letters."));
    }
    if !matches!(kind, "publishable" | "secret") {
        return Err(Error::invalid("A key is publishable or secret."));
    }
    Ok(make(
        studio,
        name,
        kind,
        &scopes::check(&words(&body["scopes"]), kind == "secret")?,
        &words(&body["allowed_ips"]),
        &words(&body["allowed_routes"]),
        time(&body["expires_at"])?,
    )
    .await?)
}

/// Makes another key that may do the same. The old one works for some hours more, so there is time to change it everywhere.
pub async fn rotate(studio: &Studio, id: &str, body: Value) -> Result<Value> {
    let old = find(studio, id).await?;
    if old["active"] != true {
        return Err(Error::conflict(
            "This key does not work any more. Make a new one.",
        ));
    }
    let hours = body["grace_hours"].as_i64().unwrap_or(0).clamp(0, 720) as i32;
    let made = make(
        studio,
        text(&old, "name"),
        text(&old, "role"),
        &words(&old["scopes"]),
        &words(&old["allowed_ips"]),
        &words(&old["allowed_routes"]),
        time(&old["expires_at"])?,
    )
    .await?;
    studio
        .db()
        .await?
        .execute(
            "UPDATE pb.api_keys SET revoked_at = now() + \
             make_interval(hours => $2) WHERE id = $1",
            &[&id, &hours],
        )
        .await?;
    studio.app.changed(Changed::Keys).await?;
    studio
        .audit(
            "key.rotated",
            text(&old, "name"),
            json!({"grace_hours": hours}),
        )
        .await?;
    Ok(made)
}

/// Ends a key now, also one that was to end later.
pub async fn revoke(studio: &Studio, id: &str) -> Result<Value> {
    let old = find(studio, id).await?;
    studio
        .db()
        .await?
        .execute(
            "UPDATE pb.api_keys SET revoked_at = now() WHERE id = $1 AND \
             (revoked_at IS NULL OR revoked_at > now())",
            &[&id],
        )
        .await?;
    studio.app.changed(Changed::Keys).await?;
    studio
        .audit("key.revoked", text(&old, "name"), json!({}))
        .await?;
    Ok(find(studio, id).await?)
}

/// Makes the key and its limits together: there is no moment at which it opens more than it should.
///
/// Addresses, routes and the time it ends are checked first. The key itself is only in this answer.
async fn make(
    studio: &Studio,
    name: &str,
    kind: &str,
    scopes: &[String],
    ips: &[String],
    routes: &[String],
    until: Option<DateTime<Utc>>,
) -> Result<Value> {
    if let Some(bad) = ips.iter().find(|ip| {
        ip.split('/')
            .next()
            .is_none_or(|b| b.parse::<std::net::IpAddr>().is_err())
    }) {
        return Err(Error::invalid(format!(
            "\"{bad}\" is not an address or a range, such as 203.0.113.0/24."
        )));
    }
    if let Some(bad) = routes.iter().find(|r| {
        !r.rsplit(char::is_whitespace)
            .next()
            .is_some_and(|p| p.starts_with('/'))
            || r.split_whitespace().count() > 2
    }) {
        return Err(Error::invalid(format!(
            "\"{bad}\" is not a route, such as GET /rest/v1/*."
        )));
    }
    if until.is_some_and(|u| u <= Utc::now()) {
        return Err(Error::invalid("The key would have run out already."));
    }
    let mut client = studio.db().await?;
    let tx = client.transaction().await?;
    let (id, key) = Keys::make(&tx, name, kind, studio.ctx.actor()).await?;
    let mut made: Value = tx
        .query_one(
            &format!(
                "UPDATE pb.api_keys SET scopes = $2, allowed_ips = $3, \
             allowed_routes = $4, expires_at = $5 WHERE id = $1 RETURNING {KEY}"
            ),
            &[&id, &scopes, &ips, &routes, &until],
        )
        .await?
        .get(0);
    kernel::app::audit(
        &tx,
        &studio.ctx,
        "key.created",
        name,
        json!({"kind": kind, "scopes": scopes}),
    )
    .await?;
    tx.commit().await?;
    studio.app.changed(Changed::Keys).await?;
    made["key"] = key.into();
    Ok(made)
}
