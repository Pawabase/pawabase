//! Reading what a page asked with: the query of its address, the parts of its path, and the fields of its body.
//!
//! Studio's pages send loose values. These helpers turn a missing or empty one into something harmless instead of an error, so each page's own code only
//! checks what really matters to it.

use std::collections::HashMap;

use serde_json::Value;

/// The query of an address, by name.
pub type Asked = HashMap<String, String>;

/// A text of a body, or nothing when it has none by that name.
pub fn text<'a>(body: &'a Value, name: &str) -> &'a str {
    body[name].as_str().unwrap_or_default()
}
/// A value of the query. One that is empty counts as not there.
pub fn asked<'a>(query: &'a Asked, name: &str) -> Option<&'a str> {
    query
        .get(name)
        .map(String::as_str)
        .filter(|value| !value.is_empty())
}
/// A number of the query, or `or`, kept between `low` and `high`.
pub fn number(query: &Asked, name: &str, or: i64, low: i64, high: i64) -> i64 {
    asked(query, name)
        .and_then(|value| value.parse().ok())
        .unwrap_or(or)
        .clamp(low, high)
}
/// One part of an address, with everything that could mean something there written as `%XX`.
pub fn encode(part: &str) -> String {
    let mut out = String::new();
    for b in part.bytes() {
        if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
            out.push(b as char);
        } else {
            out += &format!("%{b:02X}");
        }
    }
    out
}

/// The other way round. A `%` that is not followed by two digits is taken as it is.
pub fn decode(part: &str) -> String {
    let (bytes, mut out, mut i) = (part.as_bytes(), Vec::new(), 0);
    while i < bytes.len() {
        if bytes[i] == b'%'
            && let Some(b) = part
                .get(i + 1..i + 3)
                .and_then(|h| u8::from_str_radix(h, 16).ok())
        {
            out.push(b);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}
