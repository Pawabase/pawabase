//! Sends a file: all of it, a part, or word that the one someone has is still right.
//!
//! Files come from people. Whatever one of them is, a browser must not run it on this address, where it could act as whoever opens it.

use axum::{body::Body, http::{HeaderMap, HeaderName, HeaderValue, StatusCode, header}, response::Response};
use chrono::{DateTime, SubsecRound, Utc};
use kernel::{Error, Result};
use crate::{Files, names, object::Object};

#[derive(Clone, Copy)] pub enum Cache { Public(i32), Private(i32), Never }
/// `save`: under which name to save it; an empty one is its own.
pub struct How { pub head: bool, pub save: Option<String>, pub cache: Cache }

const DATE: &str = "%a, %d %b %Y %H:%M:%S GMT";
/// What a browser may show. Everything else, HTML and SVG first of all, is saved.
const SHOWN: [&str; 25] = ["image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "image/heic", "image/x-icon", "image/vnd.microsoft.icon", "video/mp4", "video/webm", "video/ogg", "video/quicktime",
    "audio/mpeg", "audio/mp4", "audio/ogg", "audio/wav", "audio/x-wav", "audio/webm", "audio/flac", "audio/aac", "application/pdf", "application/json", "text/plain", "text/csv"];
fn plain(content_type: &str) -> String { content_type.split(';').next().unwrap_or_default().trim().to_ascii_lowercase() }

/// `Content-Disposition`, with a name any browser reads.
pub fn disposition(content_type: &str, name: &str, save: Option<&str>) -> String {
    let kind = if save.is_some() || !SHOWN.contains(&plain(content_type).as_str()) { "attachment" } else { "inline" };
    let name: String = names::last(save.filter(|s| !s.trim().is_empty()).unwrap_or(name)).chars().filter(|c| !c.is_control()).take(200).collect();
    let simple: String = name.chars().map(|c| if c.is_ascii() && !matches!(c, '"' | '\\' | '%') { c } else { '_' }).collect();
    if simple == name { format!("{kind}; filename=\"{simple}\"") } else { format!("{kind}; filename=\"{simple}\"; filename*=UTF-8''{}", names::encode(&name).replace('/', "%2F")) }
}
#[derive(Debug, PartialEq)] enum Part { Whole, From(u64, u64), Nowhere }
/// One range. Several at once are answered with the whole file, which is allowed and bounded.
fn range(asked: Option<&str>, size: u64) -> Part {
    let Some((from, to)) = asked.and_then(|r| r.trim().strip_prefix("bytes=")).filter(|r| !r.contains(',')).and_then(|r| r.split_once('-')) else { return Part::Whole };
    let (from, to) = (from.trim(), to.trim());
    let digits = |t: &str| t.bytes().all(|b| b.is_ascii_digit());
    if !digits(from) || !digits(to) || from.is_empty() && to.is_empty() { return Part::Whole; }
    let number = |t: &str| t.parse::<u64>().unwrap_or(u64::MAX);
    if from.is_empty() { let last = number(to).min(size); return if last == 0 { Part::Nowhere } else { Part::From(size - last, size - 1) }; }
    let (from, to) = (number(from), if to.is_empty() { u64::MAX } else { number(to) });
    if to < from { Part::Whole } else if from >= size { Part::Nowhere } else { Part::From(from, to.min(size - 1)) }
}
fn when(value: &str) -> Option<DateTime<Utc>> { DateTime::parse_from_rfc2822(value).ok().map(|d| d.to_utc()) }
fn names_it(list: &str, etag: &str) -> bool { list.split(',').map(str::trim).any(|t| t == "*" || t.trim_start_matches("W/").trim_matches('"') == etag) }

impl Cache {
    fn value(self) -> String {
        let of = |who: &str, seconds: i32| if seconds > 0 { format!("{who}, max-age={seconds}") } else { format!("{who}, no-cache") };
        match self { Self::Public(s) => of("public", s), Self::Private(s) => of("private", s), Self::Never => "private, no-store".into() }
    }
}
/// Everything about a file but its bytes.
pub fn headers(response: &mut Response, content_type: &str, disposition: &str, etag: &str, changed: DateTime<Utc>, cache: Cache) {
    let mut set = |name: HeaderName, value: &str| if let Ok(value) = HeaderValue::from_str(value) { response.headers_mut().insert(name, value); };
    set(header::CONTENT_TYPE, content_type);
    set(header::CONTENT_DISPOSITION, disposition);
    set(header::ETAG, &format!("\"{etag}\""));
    set(header::LAST_MODIFIED, &changed.format(DATE).to_string());
    set(header::CACHE_CONTROL, &cache.value());
    if !matches!(cache, Cache::Public(_)) { set(header::VARY, "apikey, authorization"); }
    set(header::X_CONTENT_TYPE_OPTIONS, "nosniff");
    // a browser's own PDF reader does not open in a sandbox, and runs nothing of ours
    if plain(content_type) != "application/pdf" { set(header::CONTENT_SECURITY_POLICY, "default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; img-src 'self'; sandbox"); }
    set(header::REFERRER_POLICY, "no-referrer");
    set(HeaderName::from_static("cross-origin-resource-policy"), "cross-origin");
}
/// What someone has is still right.
pub fn unchanged(asked: &HeaderMap, etag: &str, changed: DateTime<Utc>) -> bool {
    let text = |name| asked.get(name).and_then(|v: &HeaderValue| v.to_str().ok());
    match text(header::IF_NONE_MATCH) { Some(list) => names_it(list, etag), None => text(header::IF_MODIFIED_SINCE).and_then(when).is_some_and(|since| changed.trunc_subsecs(0) <= since) }
}

impl Files {
    pub async fn serve(&self, object: &Object, how: How, asked: &HeaderMap) -> Result<Response> {
        let text = |name| asked.get(name).and_then(|v: &HeaderValue| v.to_str().ok());
        let (size, disposition) = (object.size as u64, disposition(&object.content_type, &object.name, how.save.as_deref()));
        let mut response = Response::new(Body::empty());
        headers(&mut response, &object.content_type, &disposition, &object.etag, object.updated_at, how.cache);
        if object.metadata.as_object().is_some_and(|m| !m.is_empty()) && let Ok(value) = HeaderValue::from_bytes(object.metadata.to_string().as_bytes()) { response.headers_mut().insert("x-pawabase-metadata", value); }
        response.headers_mut().insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
        if text(header::IF_MATCH).is_some_and(|list| !names_it(list, &object.etag)) { return Err(Error::new(StatusCode::PRECONDITION_FAILED, "changed", "The file is not the one you know.")); }
        if unchanged(asked, &object.etag, object.updated_at) { *response.status_mut() = StatusCode::NOT_MODIFIED; return Ok(response); }
        // a part of another version is of no use
        let same = text(header::IF_RANGE).is_none_or(|v| v.trim_matches('"') == object.etag && !v.starts_with("W/") || when(v).is_some_and(|d| d == object.updated_at.trunc_subsecs(0)));
        let part = if same && !how.head { range(text(header::RANGE), size) } else { Part::Whole };
        let (first, length) = match part {
            Part::Whole => (0, size),
            Part::From(first, last) => { *response.status_mut() = StatusCode::PARTIAL_CONTENT; response.headers_mut().insert(header::CONTENT_RANGE, HeaderValue::from_str(&format!("bytes {first}-{last}/{size}")).map_err(Error::internal)?); (first, last + 1 - first) }
            Part::Nowhere => {
                let mut refused = axum::response::IntoResponse::into_response(Error::new(StatusCode::RANGE_NOT_SATISFIABLE, "no_such_range", format!("The file has {size} bytes.")));
                refused.headers_mut().insert(header::CONTENT_RANGE, HeaderValue::from_str(&format!("bytes */{size}")).map_err(Error::internal)?);
                return Ok(refused);
            }
        };
        response.headers_mut().insert(header::CONTENT_LENGTH, HeaderValue::from(length));
        if how.head || length == 0 { return Ok(response); }
        let bytes = self.store.get(&object.blob, first, first + length - 1).await?.ok_or_else(|| Error::internal(format!("the bytes of {}/{} ({}) are not in the store", object.bucket, object.name, object.blob)))?;
        *response.body_mut() = Body::from_stream(bytes);
        Ok(response)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ranges() {
        for (asked, part) in [("bytes=0-3", Part::From(0, 3)), ("bytes=5-", Part::From(5, 9)), ("bytes=-3", Part::From(7, 9)), ("bytes=-99", Part::From(0, 9)), ("bytes=2-99999999999999999999999", Part::From(2, 9)), ("bytes=10-", Part::Nowhere),
            ("bytes=-0", Part::Nowhere), ("bytes=3-1", Part::Whole), ("bytes=-", Part::Whole), ("bytes=a-b", Part::Whole), ("bytes=0-1,3-4", Part::Whole), ("lines=1-2", Part::Whole)] { assert_eq!(range(Some(asked), 10), part, "{asked}"); }
        assert_eq!(range(Some("bytes=0-"), 0), Part::Nowhere);
    }
    #[test]
    fn dispositions() {
        assert_eq!(disposition("image/png", "u1/me.png", None), "inline; filename=\"me.png\"");
        assert_eq!(disposition("text/html; charset=utf-8", "a.html", None), "attachment; filename=\"a.html\"");
        assert_eq!(disposition("image/svg+xml", "a.svg", None), "attachment; filename=\"a.svg\"");
        assert_eq!(disposition("image/png", "a.png", Some("x\"\r\nset-cookie: a/ü.png")), "attachment; filename=\"_.png\"; filename*=UTF-8''%C3%BC.png");
    }
}
