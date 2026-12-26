//! What the request says it has already, and which part it wants: `Range`, `If-None-Match` and
//! their kin.

use axum::http::{HeaderMap, HeaderValue, header};
use chrono::{DateTime, SubsecRound, Utc};

/// Which part of a file was asked for, both ends included.
#[derive(Debug, PartialEq)]
pub(crate) enum RequestedRange {
    Whole,
    From(u64, u64),
    Nowhere,
}

/// Reads `Range`. Several ranges at once are answered with the whole file, which is allowed and
/// bounded.
pub(crate) fn parse_range(asked: Option<&str>, size: u64) -> RequestedRange {
    let Some((from, to)) = asked
        .and_then(|r| r.trim().strip_prefix("bytes="))
        .filter(|r| !r.contains(','))
        .and_then(|r| r.split_once('-'))
    else {
        return RequestedRange::Whole;
    };
    let (from, to) = (from.trim(), to.trim());
    let digits = |t: &str| t.bytes().all(|b| b.is_ascii_digit());
    if !digits(from) || !digits(to) || from.is_empty() && to.is_empty() {
        return RequestedRange::Whole;
    }
    let number = |t: &str| t.parse::<u64>().unwrap_or(u64::MAX);
    if from.is_empty() {
        let last = number(to).min(size);
        return if last == 0 {
            RequestedRange::Nowhere
        } else {
            RequestedRange::From(size - last, size - 1)
        };
    }
    let (from, to) = (
        number(from),
        if to.is_empty() { u64::MAX } else { number(to) },
    );
    if to < from {
        RequestedRange::Whole
    } else if from >= size {
        RequestedRange::Nowhere
    } else {
        RequestedRange::From(from, to.min(size - 1))
    }
}

/// Reads a date as HTTP writes it.
pub(crate) fn parse_http_date(value: &str) -> Option<DateTime<Utc>> {
    DateTime::parse_from_rfc2822(value).ok().map(|d| d.to_utc())
}

/// Whether a list of etags names this one. Weak ones count: the bytes of a file never change
/// under one etag.
pub(crate) fn names_etag(list: &str, etag: &str) -> bool {
    list.split(',')
        .map(str::trim)
        .any(|t| t == "*" || t.trim_start_matches("W/").trim_matches('"') == etag)
}

/// Whether what the caller has is still right, by its etag or else by its date.
pub fn is_unchanged(asked: &HeaderMap, etag: &str, changed: DateTime<Utc>) -> bool {
    let text = |name| asked.get(name).and_then(|v: &HeaderValue| v.to_str().ok());
    match text(header::IF_NONE_MATCH) {
        Some(list) => names_etag(list, etag),
        None => text(header::IF_MODIFIED_SINCE)
            .and_then(parse_http_date)
            .is_some_and(|since| changed.trunc_subsecs(0) <= since),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ranges() {
        for (asked, part) in [
            ("bytes=0-3", RequestedRange::From(0, 3)),
            ("bytes=5-", RequestedRange::From(5, 9)),
            ("bytes=-3", RequestedRange::From(7, 9)),
            ("bytes=-99", RequestedRange::From(0, 9)),
            (
                "bytes=2-99999999999999999999999",
                RequestedRange::From(2, 9),
            ),
            ("bytes=10-", RequestedRange::Nowhere),
            ("bytes=-0", RequestedRange::Nowhere),
            ("bytes=3-1", RequestedRange::Whole),
            ("bytes=-", RequestedRange::Whole),
            ("bytes=a-b", RequestedRange::Whole),
            ("bytes=0-1,3-4", RequestedRange::Whole),
            ("lines=1-2", RequestedRange::Whole),
        ] {
            assert_eq!(parse_range(Some(asked), 10), part, "{asked}");
        }
        assert_eq!(parse_range(Some("bytes=0-"), 0), RequestedRange::Nowhere);
    }
}
