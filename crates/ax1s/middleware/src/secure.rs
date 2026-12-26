//! Headers that tell browsers to be careful.

use ax1s_core::IntoDuration;
use ax1s_http::{HeaderName, HeaderValue, Middleware, Next, Request, Response, header};

/// Adds security headers to every answer. A header that your handler has set stays as it is.
///
/// | Header | Value |
/// |---|---|
/// | `X-Content-Type-Options` | `nosniff` |
/// | `X-Frame-Options` | `DENY` |
/// | `Referrer-Policy` | `strict-origin-when-cross-origin` |
/// | `Cross-Origin-Opener-Policy` | `same-origin` |
///
/// ```
/// use ax1s_middleware::Secure;
///
/// let secure = Secure::new()
///     .csp("default-src 'self'")
///     .frames("SAMEORIGIN")
///     .hsts("365d");
/// ```
#[derive(Debug, Clone)]
pub struct Secure {
    headers: Vec<(HeaderName, HeaderValue)>,
}

impl Secure {
    /// The headers above. `Strict-Transport-Security` is only sent when you ask for it with
    /// [`hsts`](Secure::hsts), and `Content-Security-Policy` with [`csp`](Secure::csp).
    pub fn new() -> Self {
        Self {
            headers: Vec::new(),
        }
        .set("x-content-type-options", "nosniff")
        .set("x-frame-options", "DENY")
        .set("referrer-policy", "strict-origin-when-cross-origin")
        .set("cross-origin-opener-policy", "same-origin")
    }

    /// Browsers use only HTTPS for this host from now on, for this long.
    ///
    /// Browsers remember it. Begin with a short time, and ask for it only when HTTPS works.
    #[track_caller]
    pub fn hsts(self, time: impl IntoDuration) -> Self {
        let seconds = time.into_duration().as_secs();
        self.set("strict-transport-security", &format!("max-age={seconds}"))
    }

    /// Like [`hsts`](Secure::hsts), for every subdomain as well.
    #[track_caller]
    pub fn hsts_with_subdomains(self, time: impl IntoDuration) -> Self {
        let seconds = time.into_duration().as_secs();
        self.set(
            "strict-transport-security",
            &format!("max-age={seconds}; includeSubDomains"),
        )
    }

    /// Where a page may load things from: `Content-Security-Policy`.
    #[track_caller]
    pub fn csp(self, policy: &str) -> Self {
        self.set("content-security-policy", policy)
    }

    /// Who may show your pages in a frame: `DENY` or `SAMEORIGIN`.
    #[track_caller]
    pub fn frames(self, who: &str) -> Self {
        self.set("x-frame-options", who)
    }

    /// How much other sites learn about where a visitor comes from: `Referrer-Policy`.
    #[track_caller]
    pub fn referrer(self, policy: &str) -> Self {
        self.set("referrer-policy", policy)
    }

    /// What pages may use, such as the camera: `Permissions-Policy`.
    #[track_caller]
    pub fn permissions(self, policy: &str) -> Self {
        self.set("permissions-policy", policy)
    }

    /// Sets any header.
    ///
    /// # Panics
    /// When the name or the value cannot be in a header.
    #[track_caller]
    pub fn set(mut self, name: &str, value: &str) -> Self {
        let Ok(header) = name.parse::<HeaderName>() else {
            panic!("{name:?} is not a header name.")
        };
        let Ok(value) = HeaderValue::from_str(value) else {
            panic!("{value:?} cannot be the value of the header {name}.")
        };
        self.headers.retain(|(other, _)| *other != header);
        self.headers.push((header, value));
        self
    }

    /// Leaves a header out.
    pub fn without(mut self, name: &str) -> Self {
        self.headers
            .retain(|(header, _)| !header.as_str().eq_ignore_ascii_case(name));
        self
    }
}

impl Default for Secure {
    fn default() -> Self {
        Self::new()
    }
}

impl Middleware for Secure {
    async fn call(&self, req: Request, next: Next) -> Response {
        let mut response = next.run(req).await;
        for (name, value) in &self.headers {
            if let header::Entry::Vacant(place) = response.headers_mut().entry(name) {
                place.insert(value.clone());
            }
        }
        response
    }
}
