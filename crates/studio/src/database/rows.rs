//! The rows of any table, a page at a time.

use kernel::policy::{Params, ident};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::database::tables::columns;
use crate::request::{Asked, asked, number};

/// What must not be read on a page, even by the owner.
fn secret(name: &str) -> bool {
    ["password", "hash", "sealed", "old_sealed", "credential"].contains(&name)
}
/// A page of rows, filtered, searched and in order as the page asked.
///
/// Column names go into the statement itself, so each is looked up in the table's own list first and quoted. Values only ever go in as parameters.
pub async fn rows(studio: &Studio, schema: &str, name: &str, query: &Asked) -> Result<Value> {
    let all = columns(studio, schema, name).await?;
    let column = |n: &str| {
        if all.iter().any(|c| c["name"] == n) {
            Ok(ident(n))
        } else {
            Err(Error::invalid(format!(
                "There is no column called \"{n}\"."
            )))
        }
    };
    let (limit, offset) = (
        number(query, "limit", 50, 1, 500),
        number(query, "offset", 0, 0, 100_000_000),
    );
    let mut params = Params::default();
    let mut only = Vec::new();
    if let Some(c) = asked(query, "filter_column") {
        let c = column(c)?;
        let value = query.get("filter_value").cloned().unwrap_or_default();
        only.push(match asked(query, "filter_op").unwrap_or("contains") {
            "eq" => format!("t.{c}::text = {}", params.text(value)),
            "contains" => format!(
                "strpos(lower(t.{c}::text), lower({})) > 0",
                params.text(value)
            ),
            "null" => format!("t.{c} IS NULL"),
            "not_null" => format!("t.{c} IS NOT NULL"),
            _ => {
                return Err(Error::invalid(
                    "A filter is eq, contains, null or not_null.",
                ));
            }
        });
    }
    if let Some(words) = asked(query, "q") {
        let catalog = studio.app.catalog();
        let fields = catalog
            .tables
            .get(name)
            .filter(|_| schema == "public")
            .map(|t| t.settings.search.clone())
            .unwrap_or_default();
        if fields.is_empty() {
            return Err(Error::invalid(format!(
                "{name} has no columns to search. Choose them in its settings."
            )));
        }
        let at = params.text(words.to_owned());
        only.push(format!(
            "({})",
            fields
                .iter()
                .map(|f| format!("strpos(lower(t.{}::text), lower({at})) > 0", ident(f)))
                .collect::<Vec<_>>()
                .join(" OR ")
        ));
    }
    let filter = if only.is_empty() {
        String::new()
    } else {
        format!(" WHERE {}", only.join(" AND "))
    };
    let order = match asked(query, "sort") {
        Some(c) => format!(
            " ORDER BY t.{} {}",
            column(c)?,
            if asked(query, "order") == Some("desc") {
                "DESC NULLS LAST"
            } else {
                "ASC"
            }
        ),
        None => String::new(),
    };
    let from = format!("{}.{} t", ident(schema), ident(name));
    let data: Vec<Value> = studio
        .db()
        .await?
        .query(
            &format!(
                "SELECT to_jsonb(x) FROM (SELECT * FROM \
             {from}{filter}{order} LIMIT {limit} OFFSET {offset}) x"
            ),
            &params.refs(),
        )
        .await?
        .iter()
        .map(|r| r.get::<_, Value>(0))
        .map(|mut r| {
            if schema != "public"
                && let Some(r) = r.as_object_mut()
            {
                for (k, v) in r.iter_mut() {
                    if secret(k) && !v.is_null() {
                        *v = json!("hidden");
                    }
                }
            }
            r
        })
        .collect();
    let total: Option<i64> = if filter.is_empty() {
        None
    } else {
        Some(
            studio
                .db()
                .await?
                .query_one(
                    &format!("SELECT count(*) FROM {from}{filter}"),
                    &params.refs(),
                )
                .await?
                .get(0),
        )
    };
    Ok(json!({"data": data, "limit": limit, "offset": offset, "total": total}))
}
