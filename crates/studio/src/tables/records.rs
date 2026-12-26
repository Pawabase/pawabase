//! A table's rows, through the data API: its checks, its events and its errors are the ones everybody gets.

use kernel::Result;
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::{Asked, encode};

/// The address of a table's rows, or of one of them.
fn record(name: &str, id: Option<&str>) -> String {
    match id {
        Some(id) => format!("/rest/v1/{}/{}", encode(name), encode(id)),
        None => format!("/rest/v1/{}", encode(name)),
    }
}
/// A page of rows. The page's own query is passed on as it is.
pub async fn list(studio: &Studio, name: &str, query: &Asked) -> Result<Value> {
    let query: Vec<String> = query
        .iter()
        .map(|(k, v)| format!("{}={}", encode(k), encode(v)))
        .collect();
    Ok(studio
        .get(&format!("{}?{}", record(name, None), query.join("&")))
        .await?)
}

/// Adds a row.
pub async fn create(studio: &Studio, name: &str, body: Value) -> Result<Value> {
    Ok(studio.ask("POST", &record(name, None), Some(body)).await?)
}

/// Changes a row.
pub async fn change(studio: &Studio, name: &str, id: &str, body: Value) -> Result<Value> {
    Ok(studio
        .ask("PATCH", &record(name, Some(id)), Some(body))
        .await?)
}

/// Deletes a row.
pub async fn remove(studio: &Studio, name: &str, id: &str) -> Result<Value> {
    studio.ask("DELETE", &record(name, Some(id)), None).await?;
    Ok(json!({"deleted": id}))
}
