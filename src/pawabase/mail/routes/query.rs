//! The query string, for lists whose filters are all optional.

use std::collections::HashMap;

use axum::extract::Query;

/// The query string as plain names and values. Handlers read what they know and ignore the rest.
pub type Asked = Query<HashMap<String, String>>;
