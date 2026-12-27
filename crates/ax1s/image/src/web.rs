//! Pictures as answers of `ax1s-http`.

use crate::{Change, Made, change::Browser};
use ax1s_core::{IntoDuration, Result};
use ax1s_http::{FromParts, HeaderValue, IntoResponse, Parts, Response, Status, header};
use std::time::Duration;

/// Read from what stands after the `?`, together with what the browser takes.
impl FromParts for Change {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let mut change: Self = parts.uri.query().unwrap_or_default().parse()?;
        let text = |name| parts.headers.get(name).and_then(|value| value.to_str().ok());
        let accept = text(header::ACCEPT).unwrap_or_default();
        change.browser = Browser {
            webp: accept.contains("image/webp"),
            avif: accept.contains("image/avif"),
            has: text(header::IF_NONE_MATCH).map(Into::into),
        };
        Ok(change)
    }
}

/// How a picture answers.
#[derive(Debug, Clone)]
pub(crate) struct Answer {
    cache: Duration,
    /// Another browser may get another format.
    varies: bool,
    /// The browser has it already.
    has: bool,
}

impl Default for Answer {
    fn default() -> Self {
        Self { cache: Duration::from_secs(3600), varies: false, has: false }
    }
}

impl Made {
    pub(crate) fn for_browser(mut self, change: &Change, varies: bool) -> Self {
        self.answer.varies = varies;
        self.answer.has = change.browser.has.as_deref().is_some_and(|has| {
            has.split(',').any(|one| {
                let one = one.trim();
                one == "*" || one.trim_start_matches("W/") == self.etag
            })
        });
        self
    }

    /// How long browsers and the servers in between keep it: an hour, unless you say more. When
    /// the address changes with the picture, `"365d"` is right.
    #[track_caller]
    pub fn cache(mut self, time: impl IntoDuration) -> Self {
        self.answer.cache = time.into_duration();
        self
    }
}

impl IntoResponse for Made {
    fn into_response(self) -> Response {
        let Answer { cache, varies, has } = self.answer;
        let mut answer = match has {
            true => Status::NOT_MODIFIED.into_response(),
            false => self.bytes.into_response(),
        };
        let headers = answer.headers_mut();
        if !has {
            let kind = HeaderValue::from_static(self.format.content_type());
            headers.insert(header::CONTENT_TYPE, kind);
            headers.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
        }
        if varies {
            headers.insert(header::VARY, HeaderValue::from_static("accept"));
        }
        let cache = format!("public, max-age={}", cache.as_secs());
        for (name, value) in [(header::CACHE_CONTROL, cache), (header::ETAG, self.etag)] {
            // Both are made here, from digits and letters.
            if let Ok(value) = HeaderValue::from_str(&value) {
                headers.insert(name, value);
            }
        }
        answer
    }
}
