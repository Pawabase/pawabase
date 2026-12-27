//! The database as it is: every schema, table and row, SQL by hand, and queries that were saved.

use crate::engine::Result;
use serde_json::Value;

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::request::Asked;

mod query;
mod rows;
mod saved;
mod tables;

/// `/studio/api/platform/database…`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    Ok(match (method, &parts[1..]) {
        // what is there
        ("GET", []) => tables::overview(studio, query).await?,
        ("GET", ["tables", name]) => tables::table(studio, tables::schema_of(query)?, name).await?,
        ("GET", ["tables", name, "rows"]) => {
            rows::rows(studio, tables::schema_of(query)?, name, query).await?
        }
        ("DELETE", ["tables", name]) => tables::remove(studio, name, query).await?,
        // SQL by hand
        ("POST", ["query"]) => query::run(studio, &body).await?,
        ("GET", ["queries"]) => saved::list(studio).await?,
        ("POST", ["queries"]) => saved::save(studio, None, body).await?,
        ("PUT" | "PATCH", ["queries", id]) => saved::save(studio, Some(id), body).await?,
        ("DELETE", ["queries", id]) => saved::remove(studio, id).await?,
        _ => return Err(nothing()),
    }
    .into())
}
