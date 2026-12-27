//! The headers that go with a file: how it is saved, how long it is kept, and that nothing in it
//! runs.

use ax1s_http::{HeaderName, HeaderValue, Response, header};
use chrono::{DateTime, Utc};

use crate::files::objects::names;

/// How long a copy may be kept, in seconds, and by whom: anyone, only the caller's browser, or
/// nobody.
#[derive(Clone, Copy)]
pub enum CachePolicy {
    Public(i32),
    Private(i32),
    Never,
}

impl CachePolicy {
    /// As `Cache-Control` says it.
    fn value(self) -> String {
        let of = |who: &str, seconds: i32| {
            if seconds > 0 {
                format!("{who}, max-age={seconds}")
            } else {
                format!("{who}, no-cache")
            }
        };
        match self {
            Self::Public(s) => of("public", s),
            Self::Private(s) => of("private", s),
            Self::Never => "private, no-store".into(),
        }
    }
}

/// How a file is sent. `save` is the name to save it under: `None` shows it, an empty one is the
/// file's own name.
pub struct Delivery {
    pub head: bool,
    pub save: Option<String>,
    pub cache: CachePolicy,
}

/// Dates as HTTP writes them.
const HTTP_DATE: &str = "%a, %d %b %Y %H:%M:%S GMT";

/// What a browser may show. Everything else, HTML and SVG first of all, is saved.
const SHOWN_INLINE: [&str; 25] = [
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/avif",
    "image/bmp",
    "image/heic",
    "image/x-icon",
    "image/vnd.microsoft.icon",
    "video/mp4",
    "video/webm",
    "video/ogg",
    "video/quicktime",
    "audio/mpeg",
    "audio/mp4",
    "audio/ogg",
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
    "audio/flac",
    "audio/aac",
    "application/pdf",
    "application/json",
    "text/plain",
    "text/csv",
];

/// A type without its parameters: `text/html; charset=utf-8` is `text/html`.
fn bare_type(content_type: &str) -> String {
    content_type.split(';').next().unwrap_or_default().trim().to_ascii_lowercase()
}

/// The name a file is saved under, or nothing when a browser may show it.
pub fn saved_as(content_type: &str, name: &str, save: Option<&str>) -> Option<String> {
    let shown = save.is_none() && SHOWN_INLINE.contains(&bare_type(content_type).as_str());
    let name = names::base_name(save.filter(|s| !s.trim().is_empty()).unwrap_or(name));
    (!shown).then(|| name.to_owned())
}

/// `Content-Disposition`, with a name any browser reads: a plain one for old browsers, and the
/// real one encoded.
pub fn disposition(content_type: &str, name: &str, save: Option<&str>) -> String {
    let kind = if save.is_some() || !SHOWN_INLINE.contains(&bare_type(content_type).as_str()) {
        "attachment"
    } else {
        "inline"
    };
    let name: String = names::base_name(save.filter(|s| !s.trim().is_empty()).unwrap_or(name))
        .chars()
        .filter(|c| !c.is_control())
        .take(200)
        .collect();
    let simple: String = name
        .chars()
        .map(|c| if c.is_ascii() && !matches!(c, '"' | '\\' | '%') { c } else { '_' })
        .collect();
    if simple == name {
        format!("{kind}; filename=\"{simple}\"")
    } else {
        format!(
            "{kind}; filename=\"{simple}\"; filename*=UTF-8''{}",
            names::encode_path(&name).replace('/', "%2F")
        )
    }
}

/// Everything about a file but its bytes.
///
/// The content security policy is the important line: whatever a stranger uploaded, it runs no
/// script on this address.
pub fn write_headers(
    response: &mut Response,
    content_type: &str,
    disposition: &str,
    etag: &str,
    changed: DateTime<Utc>,
    cache: CachePolicy,
) {
    let mut set = |name: HeaderName, value: &str| {
        if let Ok(value) = HeaderValue::from_str(value) {
            response.headers_mut().insert(name, value);
        }
    };
    set(header::CONTENT_TYPE, content_type);
    set(header::CONTENT_DISPOSITION, disposition);
    set(header::ETAG, &format!("\"{etag}\""));
    set(header::LAST_MODIFIED, &changed.format(HTTP_DATE).to_string());
    set(header::CACHE_CONTROL, &cache.value());
    if !matches!(cache, CachePolicy::Public(_)) {
        set(header::VARY, "apikey, authorization");
    }
    set(header::X_CONTENT_TYPE_OPTIONS, "nosniff");
    // a browser's own PDF reader does not open in a sandbox, and runs nothing of ours
    if bare_type(content_type) != "application/pdf" {
        set(
            header::CONTENT_SECURITY_POLICY,
            "default-src 'none'; style-src 'unsafe-inline'; media-src \
             'self'; img-src 'self'; sandbox",
        );
    }
    set(header::REFERRER_POLICY, "no-referrer");
    set(HeaderName::from_static("cross-origin-resource-policy"), "cross-origin");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dispositions() {
        assert_eq!(disposition("image/png", "u1/me.png", None), "inline; filename=\"me.png\"");
        assert_eq!(
            disposition("text/html; charset=utf-8", "a.html", None),
            "attachment; filename=\"a.html\""
        );
        assert_eq!(disposition("image/svg+xml", "a.svg", None), "attachment; filename=\"a.svg\"");
        assert_eq!(
            disposition("image/png", "a.png", Some("x\"\r\nset-cookie: a/ü.png")),
            "attachment; filename=\"_.png\"; filename*=UTF-8''%C3%BC.png"
        );
    }
}
