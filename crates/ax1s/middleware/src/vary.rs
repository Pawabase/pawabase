//! Tells caches which request headers an answer depends on.

use ax1s_http::{HeaderMap, HeaderValue, header};

/// Adds a name to `Vary`, unless it is there.
pub(crate) fn vary(headers: &mut HeaderMap, name: &'static str) {
    let there = headers.get_all(header::VARY).iter().any(|value| {
        let text = value.to_str().unwrap_or_default();
        text.split(',')
            .map(str::trim)
            .any(|one| one == "*" || one.eq_ignore_ascii_case(name))
    });
    if !there {
        headers.append(header::VARY, HeaderValue::from_static(name));
    }
}
