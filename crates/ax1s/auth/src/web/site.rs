//! Where the app is, and its cookie.

use ax1s_http::{Cookie, Method, Parts, header};
use std::time::Duration;

/// What the app needs to know about where it is.
pub(super) struct Site {
    /// `https://example.com`, and the others that may use it.
    pub(super) origins: Vec<String>,
    pub(super) cookie: String,
    pub(super) cookie_domain: Option<String>,
    pub(super) secure: bool,
    pub(super) stay: Duration,
    pub(super) ip_header: Option<String>,
}

impl Site {
    /// The cookie with this token.
    pub(super) fn cookie(&self, value: &str) -> Cookie {
        self.fit(Cookie::new(self.cookie.clone(), value).last(self.stay))
    }

    /// Removes it.
    pub(super) fn gone(&self) -> Cookie {
        self.fit(Cookie::gone(self.cookie.clone()))
    }

    fn fit(&self, cookie: Cookie) -> Cookie {
        let cookie = cookie.secure(self.secure);
        match &self.cookie_domain {
            Some(domain) => cookie.domain(domain.clone()),
            None => cookie,
        }
    }

    /// Whether a page of ours asks. The browser sends the cookie along by itself, also when a page
    /// of someone else does.
    pub(super) fn trusts(&self, parts: &Parts) -> bool {
        // Reading is safe: other pages do not see the answer. A WebSocket they would.
        let reads = matches!(parts.method, Method::GET | Method::HEAD | Method::OPTIONS);
        if reads && !parts.headers.contains_key(header::UPGRADE) {
            return true;
        }
        let text = |name: &str| parts.headers.get(name).map(|value| value.to_str().unwrap_or("?"));
        match (text("origin"), text("sec-fetch-site")) {
            (Some(origin), _) if self.origins.iter().any(|one| one == origin) => true,
            (_, Some(from)) => matches!(from, "same-origin" | "none"),
            (Some(_), None) => false,
            // Not a browser: they all send one of the two by now.
            (None, None) => true,
        }
    }
}
