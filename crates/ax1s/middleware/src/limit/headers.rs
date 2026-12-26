//! Tells callers how things stand.

use super::gcra::{Decision, Rate};
use ax1s_core::Error;
use ax1s_http::{HeaderMap, HeaderName, IntoResponse, Response, header};
use std::time::Duration;

const LIMIT: HeaderName = HeaderName::from_static("ratelimit-limit");
const REMAINING: HeaderName = HeaderName::from_static("ratelimit-remaining");
const RESET: HeaderName = HeaderName::from_static("ratelimit-reset");

/// Whole seconds, and never too early.
fn seconds(time: Duration) -> u64 {
    time.as_secs() + u64::from(time.subsec_nanos() > 0)
}

/// The answer to one request too many.
pub(super) fn refuse(decision: &Decision) -> Response {
    let wait = seconds(decision.retry);
    let s = if wait == 1 { "" } else { "s" };
    let message = format!("Too many requests. Try again in {wait} second{s}.");
    let mut response = Error::too_many(message).into_response();
    response
        .headers_mut()
        .insert(header::RETRY_AFTER, wait.into());
    response
}

/// With several limits around one route, the one that has the least left is told.
pub(super) fn write(headers: &mut HeaderMap, rate: Rate, decision: &Decision) {
    let other = headers
        .get(REMAINING)
        .and_then(|left| left.to_str().ok()?.parse::<u64>().ok());
    if other.is_some_and(|left| left <= decision.remaining) {
        return;
    }
    headers.insert(LIMIT, rate.count.into());
    headers.insert(REMAINING, decision.remaining.into());
    headers.insert(RESET, seconds(decision.reset).into());
}
