//! Tables as Studio has them: their description, their rows, their indexes and their history.
//!
//! Studio describes a table (a *definition*); the database has one. `shape` works out what has to be done to the second for it to be the first, `apply` does
//! it, and `history` writes down how to undo it. A definition is never the truth by itself: it is read from the database each time, with only what Postgres
//! has no place for taken from what was written beside it.

use crate::engine::{Error, Result};
use serde_json::{Value, json};

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::request::{Asked, asked, text};

mod apply;
mod definitions;
mod history;
mod indexes;
mod outside;
mod records;
mod report;
pub mod shape;
mod transfer;
mod trash;

pub use indexes::indexes_of;

/// The name was sent once more, to show that this is meant. `what` is what happens then.
pub fn confirmed(body: &Value, name: &str, what: &str) -> Result<()> {
    if body["confirm"] == name {
        Ok(())
    } else {
        Err(Error::invalid(format!("Send confirm: \"{name}\" to {what}.")))
    }
}

/// There is no table with this name, or it is not one of Studio's.
pub fn missing(name: &str) -> Error {
    Error::not_found(format!("There is no table called \"{name}\"."))
}

/// `/studio/api/platform/resources…` and `schema…`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    // whatever was done to the tables a moment ago, by anyone, is seen here
    studio.app.notice().await?;
    Ok(match (method, parts) {
        // tables
        ("GET", ["resources"]) => json!({"data": studio.definitions().await?}),
        ("POST", ["resources"]) => {
            let name = text(&body, "name").trim().to_owned();
            return apply::save(studio, &name, body, true).await;
        }
        ("GET", ["resources", name]) => studio.definition(name).await?,
        ("PUT" | "PATCH", ["resources", name]) => {
            return apply::change(studio, method, name, body).await;
        }
        ("POST", ["resources", name, "delete"]) => {
            trash::delete(studio, name, body["confirm"].as_str()).await?
        }
        ("DELETE", ["resources", name]) => trash::delete(studio, name, Some(name)).await?,
        // what a table is in the database
        ("GET", ["resources", name, "schema"]) => {
            report::report(studio, &studio.definition(name).await?).await?
        }
        ("POST", ["resources", name, "schema", "apply" | "acknowledge"]) => {
            report::report(studio, &studio.definition(name).await?).await?
        }
        ("POST", ["resources", name, "schema", "purge"]) => {
            confirmed(&body, name, "remove it for good")?;
            trash::purge_table(studio, name).await?
        }
        ("GET", ["resources", name, "indexes"]) => indexes::list(studio, name).await?,
        ("POST", ["resources", name, "indexes", index, "drop"]) => {
            indexes::remove(studio, name, index, body).await?
        }
        // its history
        ("GET", ["resources", name, "migrations"]) => {
            studio.definition(name).await?;
            json!({"data": history::history(studio, Some(name)).await?})
        }
        ("POST", ["resources", name, "migrations", id, "rollback"]) => {
            history::roll_back(studio, name, id).await?
        }
        ("POST", ["resources", _, "migrations", id, "restore"]) => {
            trash::bring_back(studio, id).await?
        }
        // its rows
        ("GET", ["resources", name, "export"]) => {
            transfer::export(studio, &studio.definition(name).await?, query).await?
        }
        ("POST", ["resources", name, "import"]) => {
            transfer::import(studio, &studio.definition(name).await?, body).await?
        }
        ("GET", ["resources", name, "records"]) => records::list(studio, name, query).await?,
        ("POST", ["resources", name, "records"]) => records::create(studio, name, body).await?,
        ("PATCH", ["resources", name, "records", id]) => {
            records::change(studio, name, id, body).await?
        }
        ("DELETE", ["resources", name, "records", id]) => records::remove(studio, name, id).await?,
        // every table at once
        ("GET", ["schema"]) => report::all(studio).await?,
        ("GET", ["schema", "migrations"]) => {
            let done = history::history(studio, asked(query, "resource")).await?;
            json!({"data": done, "pending": []})
        }
        ("GET", ["schema", "tables"]) => outside::outside(studio).await?,
        ("GET", ["schema", "deleted"]) => json!({"data": trash::deleted(studio).await?}),
        ("POST", ["schema", "deleted", id, "restore"]) => trash::bring_back(studio, id).await?,
        ("DELETE", ["schema", "deleted", id]) => trash::purge_deleted(studio, id).await?,
        _ => return Err(nothing()),
    }
    .into())
}
