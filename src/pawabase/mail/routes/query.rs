//! The query string, for lists whose filters are all optional.

use ax1s_http::{Query};
use std::collections::HashMap;


/// The query string as plain names and values. Handlers read what they know and ignore the rest.
pub type Asked = Query<HashMap<String, String>>;
