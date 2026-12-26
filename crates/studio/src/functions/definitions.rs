//! Functions as people write them: their code, who may call them, and the versions they had.

use kernel::{Error, Result};
use serde_json::{Map, Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;
use crate::functions::runs::RUNS;
use crate::request::{encode, text};

/// What a new function starts as, when the page sends no code yet.
const STARTER: &str = r#"export default async (request, { env, user }) => {
  const { name = "world" } = request.method === "POST" ? await request.json() : {};
  console.log("Saying hello to", name);

  return Response.json({ message: `Hello, ${name}` });
};
"#;

/// Studio says who may call a function with a word and a list of roles; the server with one or the other.
const ACCESS: &str = "'access', CASE WHEN jsonb_typeof(f.access) = 'array' THEN \
             'user' WHEN f.access = '\"signed_in\"' THEN 'user' ELSE f.access #>> '{}' END, \
             'roles', CASE WHEN jsonb_typeof(f.access) = 'array' THEN f.access ELSE '[]' END";
/// A function in the list. Left open at the end: who may call it is put behind it.
const LIST: &str = "jsonb_build_object('name', f.name, 'version', f.version, \
             'created_at', f.created_at, 'deployed_at', v.created_at, 'calls', c.n, \
             'failures', c.bad, 'ms', c.ms, 'last_run', c.last,
    'events', (SELECT count(*) FROM fn.triggers t WHERE t.function = f.name AND t.kind = \
             'event'), 'schedules', (SELECT count(*) FROM fn.triggers t WHERE t.function = \
             f.name AND t.kind = 'schedule'), 'webhooks', (SELECT count(*) FROM fn.sources s \
             WHERE s.function = f.name),";

/// Every function, with how it did in the last day.
pub async fn list(studio: &Studio) -> Result<Answer> {
    // a week, as the history is kept
    let data = studio
        .rows(
            &format!(
                "SELECT {LIST} {ACCESS}) FROM fn.functions f JOIN \
             fn.versions v ON v.function = f.name AND v.version = f.version LEFT JOIN LATERAL \
             (SELECT count(*) n, count(*) FILTER (WHERE r.failed) bad, percentile_cont(0.5) \
             WITHIN GROUP (ORDER BY r.ms) ms, max(r.at) last
                FROM {RUNS} r WHERE r.function = f.name AND r.at >= now() - interval '24 \
             hours') c ON true ORDER BY f.name"
            ),
            &[],
        )
        .await?;
    Ok(json!({"data": data, "ready": true}).into())
}

/// Makes and deploys one. When its code does not build, the answer says which line is wrong.
pub async fn create(studio: &Studio, body: Value) -> Result<Answer> {
    let mut new = change(&body)?;
    new.insert("name".into(), body["name"].clone());
    if !new.contains_key("source") {
        new.insert("source".into(), STARTER.into());
    }
    studio
        .ask("POST", "/functions/v1/manage/functions", Some(new.into()))
        .await?;
    Ok(Answer::With(
        http::StatusCode::CREATED,
        one(studio, text(&body, "name")).await?,
    ))
}

/// Changes one; new code is deployed as its next version.
pub async fn update(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    studio
        .ask("PATCH", &at(name, ""), Some(change(&body)?.into()))
        .await?;
    Ok(one(studio, name).await?.into())
}

/// Deletes one, with its versions and what started it.
pub async fn remove(studio: &Studio, name: &str) -> Result<Answer> {
    studio.ask("DELETE", &at(name, ""), None).await?;
    done()
}

/// Its versions, newest first. One that was made by going back says to which.
pub async fn versions(studio: &Studio, name: &str) -> Result<Answer> {
    Ok(json!({
        "data": studio.rows("SELECT jsonb_build_object('version', v.version, 'at', \
                 v.created_at, 'by', v.created_by, 'packages', v.packages, 'size', length(v.code), \
                 'back_to', nullif(substring(v.note FROM '^Back to version ([0-9]+)$'), '')::int) \
                 FROM fn.versions v WHERE v.function = $1 ORDER BY v.version DESC", &[&name]).await?
    })
    .into())
}

/// One version, with its code.
pub async fn version(studio: &Studio, name: &str, v: &str) -> Result<Answer> {
    let got = studio
        .get(&at(name, &format!("/versions/{}", encode(v))))
        .await?;
    Ok(json!({
        "version": got["version"],
        "source": got["source"],
        "packages": got["packages"],
        "at": got["created_at"]
    })
    .into())
}

/// Deploys an earlier version again, as the next one.
pub async fn restore(studio: &Studio, name: &str, v: &str) -> Result<Answer> {
    studio
        .ask(
            "POST",
            &at(name, &format!("/versions/{}/restore", encode(v))),
            None,
        )
        .await?;
    Ok(one(studio, name).await?.into())
}

/// The address of a function in the functions part, with `rest` behind its name.
pub fn at(name: &str, rest: &str) -> String {
    format!("/functions/v1/manage/functions/{}{rest}", encode(name))
}
/// One function with its code, as its page opens.
pub async fn one(studio: &Studio, name: &str) -> Result<Value> {
    studio
        .row(
            &format!(
                "SELECT jsonb_build_object('name', f.name, 'source', \
             v.source, 'version', f.version, 'created_at', f.created_at, 'deployed_at', \
             v.created_at, 'packages', v.packages, 'admin', f.admin, 'sql', f.sql, {ACCESS}) \
             FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = \
             f.version WHERE f.name = $1"
            ),
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found(format!("There is no function called \"{name}\".")))
}

/// What a page sent, as the functions part takes it: only the fields that are there, and who may call it as one value.
///
/// Studio sends a word and a list of roles. Roles win over the word `user`; without any, `user` is everyone who signed in.
fn change(body: &Value) -> Result<Map<String, Value>> {
    let mut out = Map::new();
    for name in ["source", "packages", "admin", "sql"] {
        if let Some(v) = body.get(name).filter(|v| !v.is_null()) {
            out.insert(name.into(), v.clone());
        }
    }
    let roles = body["roles"].as_array().filter(|r| !r.is_empty());
    match (body["access"].as_str(), roles) {
        (Some("user") | None, Some(roles)) => {
            out.insert("access".into(), json!(roles));
        }
        (Some("user"), None) => {
            out.insert("access".into(), "signed_in".into());
        }
        (None, None) if body["roles"].is_array() => {
            out.insert("access".into(), "signed_in".into());
        }
        (Some(word @ ("key" | "public")), _) => {
            out.insert("access".into(), word.into());
        }
        (None, None) => {}
        _ => {
            return Err(Error::invalid(
                "A function can be called with a key, by people who signed in, or by anyone.",
            ));
        }
    }
    Ok(out)
}
