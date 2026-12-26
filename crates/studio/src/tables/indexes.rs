//! A table's indexes, and whose each of them is.

use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::text;
use crate::tables::apply::carry_out;
use crate::tables::shape::table_name;
use crate::tables::{confirmed, shape};

/// What kinds of indexes there are here, for the page's form.
const CAN: &str = r#"{"partial": true, "methods": ["btree", "hash", "brin", "hnsw", "ivfflat"], "descending": true, "concurrent": true}"#;

/// The same, as JSON.
pub fn can() -> Value {
    serde_json::from_str(CAN).unwrap_or_default()
}
/// Every index of a table. An index on an expression has the expression in place of a column.
const INDEXES: &str = "SELECT jsonb_build_object('physical', i.relname, 'unique', \
             x.indisunique, 'primary', x.indisprimary, 'constraint', EXISTS (SELECT 1 FROM \
             pg_constraint k WHERE k.conindid = i.oid), 'method', am.amname, 'size', \
             pg_relation_size(i.oid),
      'definition', pg_get_indexdef(i.oid), 'predicate', pg_get_expr(x.indpred, \
             x.indrelid),
      'columns', (SELECT coalesce(jsonb_agg(coalesce((SELECT a.attname FROM pg_attribute \
             a WHERE a.attrelid = x.indrelid AND a.attnum = k.n), \
             pg_get_indexdef(x.indexrelid, k.at::int, true)) ORDER BY k.at), '[]') FROM \
             unnest(x.indkey::int2[]) WITH ORDINALITY k(n, at)),
      'desc', (SELECT coalesce(jsonb_agg((SELECT a.attname FROM pg_attribute a WHERE \
             a.attrelid = x.indrelid AND a.attnum = k.n) ORDER BY k.at), '[]') FROM \
             unnest(x.indkey::int2[]) WITH ORDINALITY k(n, at) WHERE (x.indoption[(k.at - \
             1)::int] & 1) = 1))
    FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_am am ON am.oid = \
             i.relam WHERE x.indrelid = to_regclass($1) ORDER BY i.relname";
/// The indexes the database has on `table`, a name with its schema.
pub async fn indexes_of(studio: &Studio, table: &str) -> Result<Vec<Value>> {
    studio.rows(INDEXES, &[&table]).await
}
/// The same for a table of Studio's, each with where it is from: declared in the definition, made for a field, made by the server, or by somebody else.
///
/// Only the last kind can be dropped by hand. The others would be made again by the next change.
pub async fn indexes(studio: &Studio, definition: &Value) -> Result<Vec<Value>> {
    let name = text(definition, "name");
    let declared: Vec<(String, String)> = definition["indexes"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|index| {
            Some((
                text(index, "name").to_owned(),
                shape::declared(name, index).ok()?.0,
            ))
        })
        .collect();
    Ok(indexes_of(studio, &table_name(name))
        .await?
        .into_iter()
        .map(|mut index| {
            let physical = text(&index, "physical").to_owned();
            // an index's own name in the database changes with what it is, so this is the declared one only while they agree
            let mine = declared
                .iter()
                .find(|known| known.1 == physical)
                .map(|known| known.0.clone());
            let origin = if mine.is_some() {
                "declared"
            } else if index["primary"] == true
                || index["constraint"] == true
                || physical.starts_with("pb_search_")
            {
                "system"
            } else if physical.starts_with("ix_")
                || physical.starts_with("ux_")
                || index["columns"] == json!([definition["owner_field"]])
            {
                "field"
            } else {
                "external"
            };
            index["name"] = json!(mine.unwrap_or_else(|| physical.clone()));
            index["partial"] = json!(!index["predicate"].is_null());
            index["state"] = json!("ok");
            index["origin"] = json!(origin);
            index["droppable"] = json!(origin == "external");
            index
        })
        .collect())
}

/// The answer of the page of indexes.
pub async fn list(studio: &Studio, name: &str) -> Result<Value> {
    let definition = studio.definition(name).await?;
    Ok(json!({
        "data": indexes(studio, &definition).await?,
        "capabilities": can(),
        "pending": [],
        "table_exists": true
    }))
}

/// Drops an index somebody made outside Studio.
pub async fn remove(studio: &Studio, name: &str, index: &str, body: Value) -> Result<Value> {
    let definition = studio.definition(name).await?;
    confirmed(&body, name, "drop the index")?;
    let can_go = indexes(studio, &definition)
        .await?
        .iter()
        .any(|known| known["physical"] == index && known["droppable"] == true);
    if !can_go {
        return Err(Error::not_found(
            "There is no such index that can be dropped here.",
        ));
    }
    carry_out(
        studio,
        name,
        &[format!("DROP INDEX public.{}", ident(index))],
    )
    .await?;
    studio
        .audit("resource.index_dropped", name, json!({"index": index}))
        .await?;
    Ok(json!({"dropped": index}))
}
