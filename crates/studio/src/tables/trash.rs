//! Deleted tables. A table that is deleted is put aside in the schema `parked` with its rows, and can come back until somebody removes it for good.

use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::tables::apply::{carry_out, settle};
use crate::tables::history::{Entry, entry, undo, write_down};
use crate::tables::shape::{Change, table_name};

/// Puts a table aside with its rows and what was said about it.
///
/// It is taken out of the data API first, so nobody writes to it while it moves; when moving it fails it is put back there.
pub async fn delete(studio: &Studio, name: &str, confirm: Option<&str>) -> Result<Value> {
    if confirm != Some(name) {
        return Err(Error::invalid(format!(
            "Send confirm: \"{name}\" to delete the table."
        )));
    }
    let before = studio.definition(name).await?;
    if let Some(other) = studio
        .app
        .catalog()
        .tables
        .values()
        .find(|t| t.name != name && t.links.iter().any(|l| l.table == name))
    {
        return Err(Error::conflict(format!(
            "{} points at this table. Remove that column first.",
            other.name
        ))
        .code("in_use"));
    }
    let id = kernel::id();
    let aside = format!("t_{}", id.to_lowercase());
    let up = vec![
        format!("DROP TRIGGER IF EXISTS pb_events ON {}", table_name(name)),
        format!(
            "ALTER TABLE {} RENAME TO {}",
            table_name(name),
            ident(&aside)
        ),
        format!("ALTER TABLE {} SET SCHEMA parked", table_name(&aside)),
    ];
    let down = vec![
        format!("ALTER TABLE parked.{} SET SCHEMA public", ident(&aside)),
        format!(
            "ALTER TABLE {} RENAME TO {}",
            table_name(&aside),
            ident(name)
        ),
    ];
    let change = Change {
        op: "drop_table",
        column: None,
        index: None,
        detail: format!("Delete table {name}"),
        safe: false,
        up: up.clone(),
        down,
        parked: Some(format!("parked.{}", ident(&aside))),
    };
    studio
        .db()
        .await?
        .execute("DELETE FROM pb.tables WHERE name = $1", &[&name])
        .await?;
    if let Err(error) = carry_out(studio, name, &up).await {
        studio
            .db()
            .await?
            .execute(
                "INSERT INTO pb.tables (name, settings) VALUES ($1, $2) ON \
             CONFLICT DO NOTHING",
                &[
                    &name,
                    &json!(
                        studio
                            .app
                            .catalog()
                            .tables
                            .get(name)
                            .map(|t| t.settings.clone())
                    ),
                ],
            )
            .await?;
        return Err(error);
    }
    studio.forget("table", name).await?;
    let made = write_down(
        studio,
        Entry {
            name,
            kind: "delete",
            changes: &[change],
            before: Some(&before),
            after: None,
            id,
        },
    )
    .await?;
    studio
        .audit("resources.deleted", name, json!({"migration": made["id"]}))
        .await?;
    Ok(json!({"deleted": name, "migration": made}))
}

/// The tables that can still come back.
pub async fn deleted(studio: &Studio) -> Result<Vec<Value>> {
    studio
        .rows(
            "SELECT jsonb_build_object('id', c.id, 'name', c.resource, \
             'table', c.resource, 'columns', jsonb_array_length(c.before->'fields'), 'rows', \
             (SELECT greatest(k.reltuples, 0)::bigint FROM pg_class k WHERE k.oid = \
             to_regclass(c.parked[1])), 'deleted_at', c.created_at, 'actor', c.actor)
        FROM studio.changes c WHERE c.kind = 'delete' AND c.status = 'applied' AND \
             to_regclass(c.parked[1]) IS NOT NULL ORDER BY c.created_at DESC LIMIT 200",
            &[],
        )
        .await
}

/// Puts a deleted table back, with its rows, its access and its description. Its name must still be free.
pub async fn bring_back(studio: &Studio, id: &str) -> Result<Value> {
    let row = entry(studio, id, "delete").await?;
    if studio.app.catalog().tables.contains_key(&row.resource) {
        return Err(Error::conflict(format!(
            "There is another table called \"{}\" now.",
            row.resource
        ))
        .code("already_exists"));
    }
    carry_out(studio, &row.resource, &undo(&row.changes)).await?;
    settle(
        studio,
        &row.resource,
        row.before.as_ref().unwrap_or(&Value::Null),
    )
    .await?;
    studio
        .db()
        .await?
        .execute(
            "UPDATE studio.changes SET status = 'rolled_back' WHERE id = $1",
            &[&id],
        )
        .await?;
    studio
        .audit(
            "resources.restored",
            &row.resource,
            json!({"migration": id}),
        )
        .await?;
    Ok(json!({"restored": row.resource, "migration": {"id": id, "number": row.number}}))
}

/// Removes for good what was put aside by the changes where the column `which` is `value`. Those changes cannot be undone any more.
async fn purge(studio: &Studio, which: &str, value: &str) -> Result<Vec<String>> {
    let client = studio.db().await?;
    let rows = client
        .query(
            &format!(
                "SELECT id, parked, kind FROM studio.changes WHERE {which} = \
             $1 AND cardinality(parked) > 0"
            ),
            &[&value],
        )
        .await?;
    let mut gone = Vec::new();
    for r in rows {
        for p in r.get::<_, Vec<String>>(1) {
            client
                .batch_execute(&format!("DROP TABLE IF EXISTS {p} CASCADE"))
                .await?;
            gone.push(p);
        }
        // it cannot be undone any more
        client
            .execute(
                "UPDATE studio.changes SET parked = '{}', status = 'final', \
             kind = CASE WHEN kind = 'delete' THEN 'forgotten' ELSE kind END WHERE id = $1",
                &[&r.get::<_, String>(0)],
            )
            .await?;
    }
    Ok(gone)
}

/// Removes what was put aside of one table's columns.
pub async fn purge_table(studio: &Studio, name: &str) -> Result<Value> {
    let gone = purge(studio, "resource", name).await?;
    studio
        .audit("resource.purged", name, json!({"removed": gone.len()}))
        .await?;
    Ok(json!({"removed": gone}))
}

/// Removes a deleted table and its rows.
pub async fn purge_deleted(studio: &Studio, id: &str) -> Result<Value> {
    let row = entry(studio, id, "delete").await?;
    purge(studio, "id", id).await?;
    studio
        .audit("resource.purged", &row.resource, json!({"migration": id}))
        .await?;
    Ok(json!({"removed": row.resource}))
}
