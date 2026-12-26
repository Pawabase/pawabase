//! Rows in and out by the thousand, straight from and to the table.

use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::{Asked, number, text};
use crate::tables::shape::table_name;

/// Every row, up to a limit, in the order of their ids.
pub async fn export(studio: &Studio, definition: &Value, query: &Asked) -> Result<Value> {
    let name = text(definition, "name");
    let limit = number(query, "limit", 50_000, 1, 200_000);
    let table_sql = table_name(name);
    let table = studio.table(name)?;
    let data = studio
        .rows(
            &format!(
                "SELECT to_jsonb(t) FROM {table_sql} t ORDER BY {} LIMIT $1",
                ident(text(definition, "primary_key"))
            ),
            &[&limit],
        )
        .await?;
    let total: i64 = studio
        .db()
        .await?
        .query_one(&format!("SELECT count(*) FROM {table_sql}"), &[])
        .await?
        .get(0);
    Ok(json!({
        "resource": name,
        "columns": table.columns.iter().map(|c| &c.name).collect::<Vec<_>>(),
        "data": data,
        "total": total,
        "truncated": total > data.len() as i64
    }))
}

/// Rows from a file. Each is tried by itself, so one that does not fit leaves the others alone.
///
/// All of them are one transaction with a savepoint for each row; a dry run does the very same and then takes it all back. Events are left out unless they
/// are asked for: thousands of old rows are not thousands of things that happened now.
pub async fn import(studio: &Studio, definition: &Value, body: Value) -> Result<Value> {
    let name = text(definition, "name");
    let rows = body["rows"]
        .as_array()
        .filter(|r| (1..=2000).contains(&r.len()))
        .ok_or_else(|| Error::invalid("Send 1 to 2000 rows at a time."))?;
    let (upsert, dry, events) = (
        body["mode"] == "upsert",
        body["dry_run"] == true,
        body["emit_events"] == true,
    );
    let table = studio.table(name)?;
    let (table_sql, key) = (table_name(name), text(definition, "primary_key").to_owned());
    let (mut created, mut updated, mut errors, mut failed) = (0, 0, Vec::new(), 0);
    let mut client = studio.db().await?;
    let mut tx = client.transaction().await?;
    // the only thing in this transaction that looks at who asks
    tx.execute(
        "SELECT set_config('pb.context', $1, true)",
        &[&studio.ctx.cause()],
    )
    .await?;
    if !events && table.settings.events {
        tx.batch_execute(&format!(
            "ALTER TABLE {table_sql} DISABLE TRIGGER pb_events"
        ))
        .await?;
    }
    for (at, row) in rows.iter().enumerate() {
        let Some(given) = row.as_object() else {
            failed += 1;
            continue;
        };
        let columns: Vec<&String> = given
            .iter()
            .filter(|(_, v)| !v.is_null())
            .map(|(k, _)| k)
            .collect();
        let step = tx.savepoint("one").await?;
        let made: Result<bool> = async {
            if let Some(bad) = columns.iter().find(|c| table.column(c).is_none()) {
                return Err(Error::invalid(format!("There is no column called {bad}.")));
            }
            let names = columns
                .iter()
                .map(|c| ident(c))
                .collect::<Vec<_>>()
                .join(", ");
            if columns.is_empty() {
                return Err(Error::invalid("The row is empty."));
            }
            let set = columns
                .iter()
                .filter(|c| ***c != key)
                .map(|c| format!("{0} = excluded.{0}", ident(c)))
                .collect::<Vec<_>>()
                .join(", ");
            let both = if upsert && columns.contains(&&key) && !set.is_empty() {
                format!(" ON CONFLICT ({}) DO UPDATE SET {set}", ident(&key))
            } else {
                String::new()
            };
            Ok(step
                .query_one(
                    &format!(
                        "INSERT INTO {table_sql} ({names}) SELECT {names} FROM \
             jsonb_populate_record(NULL::{table_sql}, $1){both} RETURNING (xmax = 0)"
                    ),
                    &[row],
                )
                .await?
                .get(0))
        }
        .await;
        match made {
            Ok(new) => {
                if new {
                    created += 1;
                } else {
                    updated += 1;
                }
                step.commit().await?;
            }
            Err(error) => {
                step.rollback().await?;
                failed += 1;
                if errors.len() < 100 {
                    errors.push(json!({"row": at + 1, "error": error.message}));
                }
            }
        }
    }
    if !events && table.settings.events {
        tx.batch_execute(&format!("ALTER TABLE {table_sql} ENABLE TRIGGER pb_events"))
            .await?;
    }
    if dry {
        tx.rollback().await?;
    } else {
        tx.commit().await?;
        drop(client);
        studio.app.events.wake();
        studio
            .audit(
                "resource.imported",
                name,
                json!({"created": created, "updated": updated, "failed": failed}),
            )
            .await?;
    }
    Ok(json!({
        "created": created,
        "updated": updated,
        "failed": failed,
        "errors": errors,
        "rows": [],
        "dry_run": dry
    }))
}
