//! What the page of a table's schema shows.

use crate::engine::Result;
use serde_json::{Value, json};

use crate::studio::client::Studio;
use crate::studio::request::text;
use crate::studio::tables::indexes::{can, indexes};

/// A table always is what its description says: the description is read from it.
pub async fn report(studio: &Studio, definition: &Value) -> Result<Value> {
    let name = text(definition, "name");
    let last = studio
        .row(
            "SELECT jsonb_build_object('number', number, 'summary', \
             summary, 'at', created_at, 'actor', actor) FROM studio.changes WHERE resource = \
             $1 AND status = 'applied' ORDER BY number DESC LIMIT 1",
            &[&name],
        )
        .await?;
    let parked = studio
        .rows(
            "SELECT jsonb_build_object('id', c.id, 'number', c.number, \
             'summary', c.summary, 'at', c.created_at, 'name', p) FROM studio.changes c, \
             unnest(c.parked) p WHERE c.resource = $1 AND c.status = 'applied' AND c.kind = \
             'apply'",
            &[&name],
        )
        .await?;
    let table = studio.table(name)?;
    Ok(json!({
        "resource": name,
        "table": name,
        "state": "in_sync",
        "exists": true,
        "dropped": false,
        "changes": [],
        "external": [],
        "since": last.as_ref().map(|l| json!({"number": l["number"], "at": l["at"]})),
        "proposal": null,
        "pending": 0,
        "destructive": 0,
        "retained": parked,
        "indexes": indexes(studio, definition).await?,
        "index_capabilities": can(),
        "columns": table
            .columns
            .iter()
            .map(|c| json!({"name": c.name, "type": c.ty}))
            .collect::<Vec<_>>(),
        "last_applied": last
    }))
}

/// The same for every table.
pub async fn all(studio: &Studio) -> Result<Value> {
    let mut reports = Vec::new();
    for definition in studio.definitions().await? {
        reports.push(report(studio, &definition).await?);
    }
    Ok(json!({"total": reports.len(), "resources": reports, "pending": 0, "external": 0}))
}
