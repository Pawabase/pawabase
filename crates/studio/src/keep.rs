//! Things that are only written down: reusable field sets, dashboards, and what other parts say about theirs.

use kernel::{Error, Result};
use serde_json::{Value, json};
use crate::{Answer, S, nothing, text};

const SHOWN: &str = "body || jsonb_build_object('id', id, 'name', name, 'created_at', created_at, 'updated_at', updated_at)";
impl S {
    pub async fn kept(&self, kind: &str) -> Result<Vec<Value>> { self.rows(&format!("SELECT {SHOWN} FROM studio.kept WHERE kind = $1 ORDER BY name LIMIT 2000"), &[&kind]).await }
    pub async fn kept_one(&self, kind: &str, name: &str) -> Result<Option<Value>> { self.row(&format!("SELECT {SHOWN} FROM studio.kept WHERE kind = $1 AND name = $2"), &[&kind, &name]).await }
    pub async fn keep(&self, kind: &str, name: &str, body: &Value) -> Result<Value> {
        let mut body = body.clone();
        if let Some(b) = body.as_object_mut() { for own in ["id", "name", "created_at", "updated_at"] { b.remove(own); } }
        Ok(self.row(&format!("INSERT INTO studio.kept (kind, name, id, body) VALUES ($1, $2, $3, $4) ON CONFLICT (kind, name) DO UPDATE SET body = excluded.body, updated_at = now() RETURNING {SHOWN}"), &[&kind, &name, &kernel::id(), &body]).await?.unwrap_or_default())
    }
    pub async fn forget(&self, kind: &str, name: &str) -> Result<bool> { Ok(self.db().await?.execute("DELETE FROM studio.kept WHERE kind = $1 AND name = $2", &[&kind, &name]).await? > 0) }
}

pub async fn answer(s: &S, method: &str, p: &[&str], body: Value) -> Result<Answer> {
    let (kind, one) = (p[0], if p[0] == "schemas" { "schema" } else { "dashboard" });
    // a schema goes by its name, a dashboard by its id
    let named = async |key: &str| -> Result<Value> {
        let sql = format!("SELECT {SHOWN} FROM studio.kept WHERE kind = $1 AND (name = $2 OR id = $2)");
        s.row(&sql, &[&one, &key]).await?.ok_or_else(|| Error::not_found(format!("There is no {one} called \"{key}\".")))
    };
    Ok(match (method, &p[1..]) {
        ("GET", []) => json!({"data": s.kept(one).await?}),
        ("GET", [key]) => named(key).await?,
        ("POST", []) => {
            let name = text(&body, "name").trim().to_owned();
            if name.is_empty() || name.len() > 120 { return Err(Error::invalid("Give it a name.")); }
            if s.kept_one(one, &name).await?.is_some() { return Err(Error::conflict(format!("There is a {one} called \"{name}\" already.")).code("already_exists")); }
            let made = s.keep(one, &name, &body).await?;
            s.audit(&format!("{kind}.created"), &name, json!({})).await?;
            made
        }
        ("PUT" | "PATCH", [key]) => {
            let mut now = named(key).await?;
            let name = text(&now, "name").to_owned();
            if let (Some(now), Some(new)) = (now.as_object_mut(), body.as_object()) { if method == "PUT" { now.clear(); } for (k, v) in new { now.insert(k.clone(), v.clone()); } }
            let new = body["name"].as_str().filter(|n| !n.is_empty()).unwrap_or(&name).to_owned();
            if new != name { s.db().await?.execute("UPDATE studio.kept SET name = $3 WHERE kind = $1 AND name = $2", &[&one, &name, &new]).await?; }
            let made = s.keep(one, &new, &now).await?;
            s.audit(&format!("{kind}.updated"), &new, json!({})).await?;
            made
        }
        ("DELETE", [key]) => { let name = text(&named(key).await?, "name").to_owned(); s.forget(one, &name).await?; s.audit(&format!("{kind}.deleted"), &name, json!({})).await?; json!({"deleted": name}) }
        _ => return Err(nothing()),
    }.into())
}
