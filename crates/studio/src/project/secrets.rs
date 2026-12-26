//! Secrets: the values functions read, with the last one kept.
//!
//! The functions part has the value that counts, sealed. Beside it Studio keeps what people want to know about it, and the value before it, sealed the same way,
//! to go back to. No value is ever read back, except one this server made up itself, once.

use kernel::{Error, Result};
use serde_json::{Map, Value, json};

use crate::answer::{Answer, nothing};
use crate::client::Studio;
use crate::request::encode;

/// A secret in the list. The dots are only for show.
const SECRET: &str = "jsonb_build_object('name', e.name, 'description', \
             coalesce(s.description, ''), 'preview', '••••••••', 'updated_at', e.updated_at, \
             'updated_by', s.updated_by, 'version', coalesce(s.version, 1), 'rotated_at', \
             coalesce(s.rotated_at, e.updated_at), 'age_days', extract(day FROM now() - \
             coalesce(s.rotated_at, e.updated_at))::int,
    'rotate_every_days', s.rotate_every_days, 'due', coalesce(now() - s.rotated_at >= \
             make_interval(days => s.rotate_every_days), false), 'has_previous', s.previous IS \
             NOT NULL)";
/// The value of a secret, for a setting that names one.
pub async fn value(studio: &Studio, name: &str) -> Result<String> {
    studio
        .app
        .secret(name)
        .await?
        .ok_or_else(|| Error::invalid(format!("There is no secret called {name}.")))
}
/// Where a secret is read from: the value functions have, with what Studio knows of it.
const FROM: &str = "fn.env e LEFT JOIN studio.secrets s ON s.name = e.name";

/// One secret, by its name.
async fn find(studio: &Studio, name: &str) -> Result<Value> {
    studio
        .row(
            &format!("SELECT {SECRET} FROM {FROM} WHERE e.name = $1"),
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such secret."))
}

/// Writes a new value. The old one goes beside the new one before that is written.
async fn put(studio: &Studio, name: &str, value: &str) -> Result<()> {
    let sql = "INSERT INTO studio.secrets (name, version, previous, \
             updated_by, rotated_at) SELECT $1, CASE WHEN e.name IS NULL THEN 1 ELSE 2 END, \
             e.sealed, $2, now() FROM (SELECT 1) x LEFT JOIN fn.env e ON e.name = $1
            ON CONFLICT (name) DO UPDATE SET version = studio.secrets.version + 1, \
             previous = excluded.previous, updated_by = excluded.updated_by, rotated_at = \
             now()";
    studio
        .db()
        .await?
        .execute(sql, &[&name, &studio.ctx.actor()])
        .await?;
    let values = Map::from_iter([(name.to_owned(), value.into())]);
    studio
        .ask(
            "PUT",
            "/functions/v1/manage/values",
            Some(Value::Object(values)),
        )
        .await?;
    Ok(())
}

/// After how many days somebody wants to be reminded to change a secret. 0 is never.
fn reminder(days: &Value) -> Result<Option<i32>> {
    match days.as_i64() {
        None | Some(0) => Ok(None),
        Some(days) if (1..=3650).contains(&days) => Ok(Some(days as i32)),
        _ => Err(Error::invalid("A reminder comes after 1 to 3650 days.")),
    }
}

/// `/studio/api/platform/secrets…`.
pub async fn secrets(studio: &Studio, method: &str, parts: &[&str], body: Value) -> Result<Answer> {
    Ok(match (method, parts) {
        ("GET", []) => json!({
            "data": studio
                .rows(&format!("SELECT {SECRET} FROM {FROM} ORDER BY e.name"), &[])
                .await?
        }),
        ("GET", [name]) => find(studio, name).await?,
        ("PUT", [name]) => set(studio, name, body).await?,
        ("PATCH", [name]) => describe(studio, name, body).await?,
        ("POST", [name, "rotate"]) => rotate(studio, name, body).await?,
        ("POST", [name, "rollback"]) => roll_back(studio, name).await?,
        ("DELETE", [name]) => remove(studio, name).await?,
        _ => return Err(nothing()),
    }
    .into())
}

/// Makes a secret, or gives it another value.
pub async fn set(studio: &Studio, name: &str, body: Value) -> Result<Value> {
    if name.is_empty()
        || name.len() > 128
        || !name.starts_with(|c: char| c.is_ascii_uppercase())
        || !name
            .chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
    {
        return Err(Error::invalid(
            "A secret's name is in capitals, such as STRIPE_KEY.",
        ));
    }
    let every = reminder(&body["rotate_every_days"])?;
    put(
        studio,
        name,
        body["value"]
            .as_str()
            .filter(|v| !v.is_empty())
            .ok_or_else(|| Error::invalid("A secret needs a value."))?,
    )
    .await?;
    studio
        .db()
        .await?
        .execute(
            "UPDATE studio.secrets SET description = coalesce($2, \
             description), rotate_every_days = coalesce($3, rotate_every_days) WHERE name = \
             $1",
            &[&name, &body["description"].as_str(), &every],
        )
        .await?;
    studio.audit("secret.set", name, json!({})).await?;
    Ok(json!({"name": name, "reference": format!("secret://{name}")}))
}

/// Changes what is said about a secret; its value stays. One that was made elsewhere is written down here now.
pub async fn describe(studio: &Studio, name: &str, body: Value) -> Result<Value> {
    find(studio, name).await?;
    let days = reminder(&body["rotate_every_days"])?;
    studio
        .db()
        .await?
        .execute(
            "INSERT INTO studio.secrets (name, description, \
             rotate_every_days, rotated_at) SELECT name, coalesce($2, ''), $3, updated_at FROM \
             fn.env WHERE name = $1 ON CONFLICT (name) DO UPDATE SET description = \
             coalesce($2, studio.secrets.description), rotate_every_days = CASE WHEN $4 THEN \
             $3 ELSE studio.secrets.rotate_every_days END",
            &[
                &name,
                &body["description"].as_str(),
                &days,
                &!body["rotate_every_days"].is_null(),
            ],
        )
        .await?;
    studio.audit("secret.updated", name, json!({})).await?;
    Ok(find(studio, name).await?)
}

/// Gives a secret a new value: the one that was sent, or one that is made here.
pub async fn rotate(studio: &Studio, name: &str, body: Value) -> Result<Value> {
    find(studio, name).await?;
    let given = body["value"].as_str().filter(|v| !v.is_empty());
    let new = given.map_or_else(|| kernel::crypto::word(32), str::to_owned);
    put(studio, name, &new).await?;
    let version = find(studio, name).await?["version"].clone();
    studio
        .audit("secret.rotated", name, json!({"version": version}))
        .await?;
    Ok(
        // one we made is shown once, here
        if given.is_some() {
            json!({"name": name, "version": version})
        } else {
            json!({"name": name, "version": version, "value": new})
        },
    )
}

/// Goes back to the value before. Doing it twice comes back to the one from now.
pub async fn roll_back(studio: &Studio, name: &str) -> Result<Value> {
    let old: Vec<u8> = studio
        .db()
        .await?
        .query_opt(
            "SELECT previous FROM studio.secrets WHERE name = $1 AND previous IS NOT NULL",
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no earlier value to go back to."))?
        .get(0);
    let old = studio
        .app
        .seal
        .open(&format!("value {name}"), &old)
        .map_err(Error::internal)?;
    put(studio, name, &String::from_utf8_lossy(&old)).await?;
    studio.audit("secret.rolled_back", name, json!({})).await?;
    Ok(json!({"name": name, "version": find(studio, name).await?["version"]}))
}

/// Deletes a secret, its value before with it.
pub async fn remove(studio: &Studio, name: &str) -> Result<Value> {
    find(studio, name).await?;
    studio
        .ask(
            "DELETE",
            &format!("/functions/v1/manage/values/{}", encode(name)),
            None,
        )
        .await?;
    studio
        .db()
        .await?
        .execute("DELETE FROM studio.secrets WHERE name = $1", &[&name])
        .await?;
    studio.audit("secret.deleted", name, json!({})).await?;
    Ok(json!({"ok": true}))
}
