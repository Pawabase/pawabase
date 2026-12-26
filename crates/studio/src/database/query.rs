//! SQL someone wrote by hand.

use kernel::{Error, Result};
use serde_json::{Map, Value, json};

use crate::client::Studio;
use crate::request::text;

/// Whether SQL only reads. When in doubt it does not; the server holds it to that either way.
fn reads(sql: &str) -> bool {
    let first = sql
        .trim_start()
        .split(|c: char| !c.is_ascii_alphabetic())
        .next()
        .unwrap_or_default()
        .to_ascii_lowercase();
    ["select", "with", "explain", "show", "values", "table"].contains(&first.as_str())
}
/// Runs one statement through the data API's own SQL address, which holds the limits and runs a reading one as a reading one.
///
/// A row comes from there as a list; the pages want each as an object with the columns' names.
pub async fn run(studio: &Studio, body: &Value) -> Result<Value> {
    let sql = text(body, "sql");
    let write = body["allow_write"] == true;
    if !write && !reads(sql) {
        return Err(Error::invalid(
            "This statement writes. Allow writes to run it.",
        ));
    }
    let got = studio
        .ask(
            "POST",
            "/rest/v1/manage/sql",
            Some(json!({"sql": sql, "write": write})),
        )
        .await?;
    let names: Vec<String> = got["columns"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|c| text(c, "name").to_owned())
        .collect();
    let rows: Vec<Value> = got["rows"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|r| {
            Value::Object(
                names
                    .iter()
                    .cloned()
                    .zip(r.as_array().cloned().unwrap_or_default())
                    .collect::<Map<_, _>>(),
            )
        })
        .collect();
    if names.is_empty() && write {
        return Ok(json!({"rows": [], "affected": got["count"]}));
    }
    Ok(json!({
        "rows": rows,
        "columns": names,
        "truncated": got["more"] == true || got["truncated"] == true
    }))
}
