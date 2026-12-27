//! Smaller answers.

mod accept;
mod encoder;
mod stream;

use crate::vary::vary;
use accept::Encoding;
use ax1s_core::IntoSize;
use ax1s_http::{
    Body, HeaderMap, HeaderValue, Method, Middleware, Next, Request, Response, Status, header,
};
use encoder::Encoder;
use http_body::Body as _;
use stream::Compressed;

/// Compresses answers with brotli or gzip, whichever the caller likes best.
///
/// It works while the answer is being sent, so nothing is held back, however long it is. Left as
/// they are: answers under 1 KB, event streams, parts of files, what is compressed already, and
/// everything that is not text of some kind: pictures, films, archives.
///
/// ```
/// # use ax1s_http::options; use ax1s_middleware::Compress;
/// let options = options! { wrap: [Compress::new().min("4kb")] };
/// ```
///
/// An answer that holds a secret *and* repeats what the caller sent can leak the secret through its
/// size (the BREACH attack). Set `Cache-Control: no-transform` on such an answer to leave it alone.
#[derive(Debug, Clone, Copy)]
pub struct Compress {
    min: usize,
    gzip: u32,
    brotli: u32,
}

impl Compress {
    /// Brotli with quality 4 and gzip with level 6: small enough, and quick.
    pub fn new() -> Self {
        Self { min: 1024, gzip: 6, brotli: 4 }
    }

    /// Leaves answers alone that are smaller than this.
    #[track_caller]
    pub fn min(mut self, size: impl IntoSize) -> Self {
        self.min = size.into_size();
        self
    }

    /// How hard gzip tries, from 1 to 9. `0` turns gzip off.
    pub fn gzip(mut self, level: u32) -> Self {
        self.gzip = level.min(9);
        self
    }

    /// How hard brotli tries, from 1 to 11. `0` turns brotli off. Above 5 it is slow.
    pub fn brotli(mut self, quality: u32) -> Self {
        self.brotli = quality.min(11);
        self
    }

    fn fits(&self, response: &Response) -> bool {
        let headers = response.headers();
        let status = response.status();
        // A stream does not know its size, but may have said it.
        let said = headers.get(header::CONTENT_LENGTH).and_then(|size| size.to_str().ok());
        let size = said.and_then(|size| size.parse().ok()).or(response.body().size_hint().upper());
        !status.is_informational()
            && status != Status::NO_CONTENT
            && status != Status::NOT_MODIFIED
            && status != Status::PARTIAL_CONTENT
            && size.is_none_or(|most| most >= self.min as u64)
            && !headers.contains_key(header::CONTENT_ENCODING)
            && !headers.contains_key(header::CONTENT_RANGE)
            && !says(headers, header::CACHE_CONTROL, "no-transform")
            && headers.get(header::CONTENT_TYPE).is_some_and(shrinks)
    }
}

impl Default for Compress {
    fn default() -> Self {
        Self::new()
    }
}

impl Middleware for Compress {
    async fn call(&self, req: Request, next: Next) -> Response {
        let encoding = accept::best(req.headers(), self.brotli > 0, self.gzip > 0);
        let head = req.method() == Method::HEAD;
        let mut response = next.run(req).await;
        if !self.fits(&response) {
            return response;
        }
        vary(response.headers_mut(), "accept-encoding");
        let Some(encoding) = encoding.filter(|_| !head) else {
            return response;
        };

        let (name, encoder) = match encoding {
            Encoding::Brotli => ("br", Encoder::brotli(self.brotli)),
            Encoding::Gzip => ("gzip", Encoder::gzip(self.gzip)),
        };
        let headers = response.headers_mut();
        headers.insert(header::CONTENT_ENCODING, HeaderValue::from_static(name));
        headers.remove(header::CONTENT_LENGTH);
        headers.remove(header::ACCEPT_RANGES);
        weaken_etag(headers);
        response.map(|body| Body::stream(Compressed::new(body, encoder)))
    }
}

/// Text of some kind. Everything else is mostly small already.
fn shrinks(content_type: &HeaderValue) -> bool {
    let text = content_type.to_str().unwrap_or_default().to_ascii_lowercase();
    let kind = text.split(';').next().unwrap_or_default().trim();
    let text_like = kind.starts_with("text/") && kind != "text/event-stream";
    text_like
        || kind.ends_with("+json")
        || kind.ends_with("+xml")
        || matches!(
            kind,
            "application/json"
                | "application/javascript"
                | "application/xml"
                | "application/x-ndjson"
                | "application/jsonl"
                | "application/wasm"
                | "application/graphql"
                | "application/yaml"
                | "font/ttf"
                | "font/otf"
                | "image/bmp"
        )
}

fn says(headers: &HeaderMap, name: header::HeaderName, word: &str) -> bool {
    let values = headers.get_all(name).iter().filter_map(|value| value.to_str().ok());
    values.flat_map(|value| value.split(',')).any(|one| one.trim().eq_ignore_ascii_case(word))
}

/// The bytes are not the same any more, so a strong tag would be a lie.
fn weaken_etag(headers: &mut HeaderMap) {
    let Some(tag) = headers.get(header::ETAG).filter(|tag| !tag.as_bytes().starts_with(b"W/"))
    else {
        return;
    };
    match HeaderValue::from_bytes(&[b"W/", tag.as_bytes()].concat()) {
        Ok(weak) => headers.insert(header::ETAG, weak),
        Err(_) => headers.remove(header::ETAG),
    };
}
