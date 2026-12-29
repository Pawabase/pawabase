//! Everything the page of one person can do.

use crate::engine::{Error, Result};
use ax1s_db::Sql;
use serde_json::{Value, json};

use crate::studio::answer::{Answer, done, nothing};
use crate::studio::client::Studio;
use crate::studio::people::activity::{activity, timeline};
use crate::studio::people::sessions::end;
use crate::studio::people::users::person;
use crate::studio::request::{Asked, encode};

/// `/studio/api/auth/users/{id}…`.
pub async fn one(
    studio: &Studio,
    method: &str,
    id: &str,
    rest: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    // where the sign-in part has this person
    let at = format!("/auth/v1/manage/users/{}", encode(id));
    Ok(match (method, rest) {
        ("GET", []) => person(studio, id).await?,
        ("PATCH", []) => change(studio, &at, id, body).await?,
        ("DELETE", []) => {
            studio.ask("DELETE", &at, None).await?;
            return done();
        }
        ("DELETE", ["avatar"]) => {
            studio.ask("PATCH", &at, Some(json!({"avatar_url": ""}))).await?;
            return done();
        }
        ("POST", ["mfa", "reset"]) => {
            studio.ask("DELETE", &format!("{at}/mfa"), None).await?;
            return done();
        }
        ("POST", ["sessions", "revoke"]) => {
            studio.ask("POST", &format!("{at}/sign-out"), Some(json!({}))).await?
        }
        ("DELETE", ["sessions", session]) => {
            end(studio, Some(id), session).await?;
            return done();
        }
        ("POST" | "DELETE", ["permissions"]) => permissions(studio, method, id, body).await?,
        ("GET", ["activity"]) => activity(studio, id).await?,
        ("GET", ["timeline"]) => timeline(studio, id, query).await?,
        ("POST", ["privacy", what @ ("export" | "erase")]) => {
            studio.ask("POST", &format!("{at}/{what}"), Some(body)).await?
        }
        ("GET", [what @ ("devices" | "api-keys")]) => studio.get(&format!("{at}/{what}")).await?,
        ("DELETE", ["devices", device]) => {
            studio.ask("DELETE", &format!("{at}/devices/{}", encode(device)), None).await?;
            return done();
        }
        _ => return Err(nothing()),
    }
    .into())
}

/// Changes a person: only the fields the page sent. Unlocking forgets the wrong passwords that were counted for their address.
pub async fn change(studio: &Studio, at: &str, id: &str, body: Value) -> Result<Value> {
    let mut change = json!({});
    for same in [
        "email",
        "email_verified",
        "password",
        "name",
        "username",
        "phone",
        "roles",
        "user_metadata",
        "app_metadata",
        "avatar_url",
    ] {
        if let Some(v) = body.get(same) {
            change[same] = v.clone();
        }
    }
    if let Some(off) = body.get("disabled") {
        change["blocked"] = off.clone();
    }
    if body["unlock"] == json!(true) {
        let now = person(studio, id).await?;
        if let Some(email) = now["email"].as_str() {
            studio.app.limits.forget(&crate::auth::counted("password", &email.to_lowercase()));
        }
        studio.audit("user.unlocked", id, json!({})).await?;
    }
    if change.as_object().is_some_and(|c| !c.is_empty()) {
        studio.ask("PATCH", &at, Some(change)).await?;
    }
    Ok(person(studio, id).await?)
}

/// Gives a person permissions of their own, beside those of their roles, or takes some away.
pub async fn permissions(studio: &Studio, method: &str, id: &str, body: Value) -> Result<Value> {
    let these: Vec<String> = serde_json::from_value(body["permissions"].clone())
        .map_err(|_| Error::invalid("permissions is a list of words."))?;
    if these.len() > 200
        || these
            .iter()
            .any(|p| p.is_empty() || p.len() > 100 || !p.bytes().all(|b| b.is_ascii_graphic()))
    {
        return Err(Error::invalid("A permission is a word, like posts.write."));
    }
    let sql = if method == "POST" {
        "UPDATE auth.users SET permissions = ARRAY(SELECT \
             unnest(permissions) UNION SELECT unnest($2::text[]) ORDER BY 1) WHERE id = $1"
    } else {
        "UPDATE auth.users SET permissions = ARRAY(SELECT \
             unnest(permissions) EXCEPT SELECT unnest($2::text[]) ORDER BY 1) WHERE id = $1"
    };
    if studio.db().run(Sql::numbered(sql, &[&id, &these])).await? == 0 {
        return Err(Error::not_found("There is no such person."));
    }
    studio
        .audit(
            "user.permissions_changed",
            id,
            json!({if method == "POST" { "given" } else { "taken" }: these}),
        )
        .await?;
    Ok(person(studio, id).await?)
}
