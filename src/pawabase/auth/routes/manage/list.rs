//! How lists are answered under `manage`.

use crate::engine::{Json};
use serde_json::{Value, json};

/// One page of a list, and how many there are altogether.
pub fn listed(data: Vec<Value>, page: i64, per_page: i64, total: i64) -> Json<Value> {
    Json(json!({"data": data, "page": page, "per_page": per_page, "total": total}))
}
