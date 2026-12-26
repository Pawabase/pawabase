//! Queries that were saved, to run again. The data API's own table has them; their descriptions are Studio's.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;

/// A saved query as the pages show it.
const SAVED: &str = "jsonb_build_object('id', q.id, 'name', q.name, \
             'description', coalesce((SELECT k.body->>'description' FROM studio.kept k WHERE \
             k.kind = 'query' AND k.name = q.id), ''), 'sql', q.sql, 'created_by', \
             q.created_by, 'created_at', q.created_at, 'updated_at', q.updated_at)";

/// Every saved query, by name.
pub async fn list(studio: &Studio) -> Result<Value> {
    Ok(json!({
        "data": studio
            .rows(
                &format!("SELECT {SAVED} FROM tablo.saved_queries q ORDER BY q.name LIMIT 500"),
                &[],
            )
            .await?
    }))
}

/// Saves a new query, or changes the one with the id `existing`. What the change leaves out stays.
pub async fn save(studio: &Studio, existing: Option<&str>, body: Value) -> Result<Value> {
    let id = existing.map_or_else(kernel::id, str::to_owned);
    let name = body["name"]
        .as_str()
        .map(str::trim)
        .filter(|name| !name.is_empty());
    let sql = body["sql"].as_str().filter(|sql| !sql.trim().is_empty());
    let row = if existing.is_none() {
        let (Some(name), Some(sql)) = (name, sql) else {
            return Err(Error::invalid("A saved query needs a name and its SQL."));
        };
        studio
            .row(
                &format!(
                    "INSERT INTO tablo.saved_queries AS q (id, name, sql, \
             created_by) VALUES ($1, $2, $3, $4) RETURNING {SAVED}"
                ),
                &[&id, &name, &sql, &studio.ctx.actor()],
            )
            .await?
    } else {
        studio
            .row(
                &format!(
                    "UPDATE tablo.saved_queries q SET name = coalesce($2, name), \
             sql = coalesce($3, sql), updated_at = now() WHERE id = $1 RETURNING {SAVED}"
                ),
                &[&id, &name, &sql],
            )
            .await?
    };
    let mut row = row.ok_or_else(|| Error::not_found("There is no such query."))?;
    if let Some(description) = body["description"].as_str() {
        studio
            .keep("query", &id, &json!({"description": description}))
            .await?;
        row["description"] = json!(description);
    }
    Ok(row)
}

/// Deletes one, with its description.
pub async fn remove(studio: &Studio, id: &str) -> Result<Value> {
    if studio
        .db()
        .await?
        .execute("DELETE FROM tablo.saved_queries WHERE id = $1", &[&id])
        .await?
        == 0
    {
        return Err(Error::not_found("There is no such query."));
    }
    studio.forget("query", id).await?;
    Ok(json!({"deleted": id}))
}
