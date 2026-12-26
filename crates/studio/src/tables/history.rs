//! What was done to each table, and undoing the last of it.
//!
//! Every change is written down with the SQL that undoes it, made at the same time as the SQL that did it. Undoing goes backwards one change at a time: each
//! was made on top of the one before.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::nothing;
use crate::client::Studio;
use crate::request::encode;
use crate::tables::apply::{carry_out, settle};
use crate::tables::shape::Change;

/// A change that is about to be written down.
pub struct Entry<'a> {
    pub name: &'a str,
    pub kind: &'a str,
    pub changes: &'a [Change],
    pub before: Option<&'a Value>,
    pub after: Option<&'a Value>,
    pub id: String,
}
/// Writes a change down under the next number of its table.
pub async fn write_down(studio: &Studio, written: Entry<'_>) -> Result<Value> {
    let summary = written
        .changes
        .iter()
        .map(|c| c.detail.as_str())
        .collect::<Vec<_>>()
        .join("; ");
    let (changes, parked): (Vec<Value>, Vec<String>) = (
        written.changes.iter().map(Change::view).collect(),
        written
            .changes
            .iter()
            .filter_map(|c| c.parked.clone())
            .collect(),
    );
    let number: i32 = studio
        .db()
        .await?
        .query_one(
            "INSERT INTO studio.changes (id, resource, number, kind, \
             summary, changes, before, after, parked, actor) SELECT $1, $2, \
             coalesce(max(number), 0) + 1, $3, $4, $5, $6, $7, $8, $9 FROM studio.changes \
             WHERE resource = $2 RETURNING number",
            &[
                &written.id,
                &written.name,
                &written.kind,
                &summary,
                &json!(changes),
                &written.before,
                &written.after,
                &parked,
                &studio.ctx.actor(),
            ],
        )
        .await?
        .get(0);
    Ok(json!({"id": written.id, "number": number}))
}

/// The SQL that undoes these changes: the last one first.
pub fn undo(changes: &[Value]) -> Vec<String> {
    changes
        .iter()
        .rev()
        .flat_map(|c| c["down"].as_array().cloned().unwrap_or_default())
        .filter_map(|v| v.as_str().map(str::to_owned))
        .collect()
}
/// A change as the pages show it.
const CHANGE: &str = "jsonb_build_object('id', c.id, 'resource', c.resource, \
             'table', c.resource, 'number', c.number, 'kind', c.kind, 'status', c.status, \
             'source', c.source, 'summary', c.summary, 'changes', c.changes,
    'up', (SELECT coalesce(jsonb_agg(l), '[]') FROM jsonb_array_elements(c.changes) x, \
             jsonb_array_elements(x->'sql') l), 'down', (SELECT coalesce(jsonb_agg(l), '[]') \
             FROM jsonb_array_elements(c.changes) x, jsonb_array_elements(x->'down') l),
    'error', NULL, 'actor', c.actor, 'created_at', c.created_at, 'can_rollback', \
             c.status = 'applied' AND c.kind = 'apply', 'has_parked', cardinality(c.parked) > \
             0)";
/// The changes of one table, or of all, newest first.
pub async fn history(studio: &Studio, name: Option<&str>) -> Result<Vec<Value>> {
    studio
        .rows(
            &format!(
                "SELECT {CHANGE} FROM studio.changes c WHERE ($1::text IS \
             NULL OR c.resource = $1) AND c.kind <> 'forgotten' ORDER BY c.created_at DESC \
             LIMIT 500"
            ),
            &[&name],
        )
        .await
}
/// A change that can still be undone, as it was written down.
pub struct Written {
    pub resource: String,
    pub changes: Vec<Value>,
    pub before: Option<Value>,
    pub number: i32,
}
/// Reads one, of the kind that is asked for. One that was undone already is not found.
pub async fn entry(studio: &Studio, id: &str, kind: &str) -> Result<Written> {
    let r = studio
        .db()
        .await?
        .query_opt(
            "SELECT resource, changes, before, parked, number FROM \
             studio.changes WHERE id = $1 AND kind = $2 AND status = 'applied'",
            &[&id, &kind],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such change, or it was undone already."))?;
    Ok(Written {
        resource: r.get(0),
        changes: serde_json::from_value(r.get(1)).unwrap_or_default(),
        before: r.get(2),
        number: r.get(4),
    })
}

/// Undoes a table's last change. Data that was put aside when a column went comes back with it.
pub async fn roll_back(studio: &Studio, name: &str, id: &str) -> Result<Value> {
    let row = entry(studio, id, "apply").await?;
    if row.resource != name {
        return Err(nothing());
    }
    let newest: i32 = studio
        .db()
        .await?
        .query_one(
            "SELECT max(number) FROM studio.changes WHERE resource = $1 \
             AND kind = 'apply' AND status = 'applied'",
            &[&name],
        )
        .await?
        .get(0);
    if newest != row.number {
        return Err(Error::conflict(
            "Undo the later changes first: they were made on top of this one.",
        )
        .code("conflict"));
    }
    let Some(before) = &row.before else {
        return Err(
            Error::conflict("This made the table. Delete the table instead.").code("conflict"),
        );
    };
    // the access may name a column that goes
    studio
        .ask(
            "PATCH",
            &format!("/rest/v1/manage/tables/{}", encode(name)),
            Some(json!({
                "settings": {
                    "operations": {},
                    "owner_field": null,
                    "search": [],
                    "hidden": [],
                    "readonly": []
                }
            })),
        )
        .await?;
    carry_out(studio, name, &undo(&row.changes)).await?;
    settle(studio, name, before).await?;
    studio
        .db()
        .await?
        .execute(
            "UPDATE studio.changes SET status = 'rolled_back' WHERE id = $1",
            &[&id],
        )
        .await?;
    studio
        .audit("resource.rolled_back", name, json!({"migration": id}))
        .await?;
    Ok(json!({"id": id, "number": row.number, "status": "rolled_back"}))
}
