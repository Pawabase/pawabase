//! Cookies.

use crate::{FromParts, IntoResponse, Parts, Response, Result};
use ax1s_core::IntoDuration;
use http::{HeaderMap, HeaderValue, header};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use std::{borrow::Cow, fmt, time::Duration};

/// A cookie to set. Unless you say otherwise, scripts cannot read it, it is only sent over HTTPS,
/// and other sites cannot send it along with what they post.
///
/// Return it in front of an answer:
///
/// ```
/// use ax1s_http::{Cookie, Cookies, get};
///
/// #[get("/theme/{name}")]
/// async fn choose(name: String) -> (Cookie, &'static str) {
///     (Cookie::new("theme", name).last("365d"), "Saved")
/// }
///
/// #[get("/theme")]
/// async fn theme(cookies: Cookies) -> String {
///     cookies.get("theme").unwrap_or("light".into()).into()
/// }
/// ```
#[derive(Debug, Clone)]
#[must_use = "return it in front of an answer"]
pub struct Cookie {
    name: Cow<'static, str>,
    value: String,
    path: Cow<'static, str>,
    domain: Option<String>,
    last: Option<Duration>,
    site: SameSite,
    secure: bool,
    hidden: bool,
}

/// When a cookie comes along with a request that another site made.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SameSite {
    /// Never.
    Strict,
    /// Only when someone follows a link.
    Lax,
    /// Always. The browser wants the cookie to be secure then.
    None,
}

/// What can stand in a value as it is.
const ESCAPED: &AsciiSet =
    &NON_ALPHANUMERIC.remove(b'-').remove(b'_').remove(b'.').remove(b'~').remove(b'!').remove(b'*');

impl Cookie {
    /// One that is gone when the browser closes. The value can be any text.
    pub fn new(name: impl Into<Cow<'static, str>>, value: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            value: value.into(),
            path: "/".into(),
            domain: None,
            last: None,
            site: SameSite::Lax,
            secure: true,
            hidden: true,
        }
    }

    /// Removes a cookie. The path and domain have to be those that it was set with.
    pub fn gone(name: impl Into<Cow<'static, str>>) -> Self {
        Self::new(name, "").last(Duration::ZERO)
    }

    /// How long it lasts.
    #[track_caller]
    pub fn last(mut self, time: impl IntoDuration) -> Self {
        self.last = Some(time.into_duration());
        self
    }

    /// Only for this path and what is below it.
    pub fn path(mut self, path: impl Into<Cow<'static, str>>) -> Self {
        self.path = path.into();
        self
    }

    /// Also for everything below this domain.
    pub fn domain(mut self, domain: impl Into<String>) -> Self {
        self.domain = Some(domain.into());
        self
    }

    /// When it comes along from other sites.
    pub fn same_site(mut self, site: SameSite) -> Self {
        self.site = site;
        self
    }

    /// Whether it is only sent over HTTPS. Turn it off for `http://localhost` in Safari, and
    /// nowhere else.
    pub fn secure(mut self, secure: bool) -> Self {
        self.secure = secure;
        self
    }

    /// Whether scripts in the page can read it.
    pub fn for_scripts(mut self, readable: bool) -> Self {
        self.hidden = !readable;
        self
    }

    /// Sets it on an answer that you have already.
    pub fn set(&self, headers: &mut HeaderMap) -> Result {
        headers.append(header::SET_COOKIE, HeaderValue::from_str(&self.to_string())?);
        Ok(())
    }
}

/// As it stands in the header.
impl fmt::Display for Cookie {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}={}", self.name, utf8_percent_encode(&self.value, ESCAPED))?;
        write!(f, "; Path={}", self.path)?;
        if let Some(domain) = &self.domain {
            write!(f, "; Domain={domain}")?;
        }
        if let Some(last) = self.last {
            write!(f, "; Max-Age={}", last.as_secs())?;
        }
        write!(f, "; SameSite={:?}", self.site)?;
        if self.secure {
            f.write_str("; Secure")?;
        }
        if self.hidden {
            f.write_str("; HttpOnly")?;
        }
        Ok(())
    }
}

impl<T: IntoResponse> IntoResponse for (Cookie, T) {
    fn into_response(self) -> Response {
        let mut answer = self.1.into_response();
        match self.0.set(answer.headers_mut()) {
            Ok(()) => answer,
            Err(error) => error.into_response(),
        }
    }
}

/// The cookies that came with a request.
#[derive(Debug, Clone, Default)]
pub struct Cookies(HeaderMap);

impl Cookies {
    /// Those in these headers.
    pub fn of(headers: &HeaderMap) -> Self {
        let mut own = HeaderMap::new();
        for value in headers.get_all(header::COOKIE) {
            own.append(header::COOKIE, value.clone());
        }
        Self(own)
    }

    /// The value of one.
    pub fn get(&self, name: &str) -> Option<Cow<'_, str>> {
        Self::find(&self.0, name)
    }

    /// The same without taking the headers.
    pub fn find<'a>(headers: &'a HeaderMap, name: &str) -> Option<Cow<'a, str>> {
        let lines = headers.get_all(header::COOKIE).iter().filter_map(|line| line.to_str().ok());
        let mut cookies =
            lines.flat_map(|line| line.split(';')).filter_map(|one| one.split_once('='));
        let (_, value) = cookies.find(|(found, _)| found.trim() == name)?;
        percent_decode_str(value.trim().trim_matches('"')).decode_utf8().ok()
    }
}

impl FromParts for Cookies {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        Ok(Self::of(&parts.headers))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cookies_go_out_and_come_back() -> Result {
        let mut headers = HeaderMap::new();
        Cookie::new("a", "x; y=é\r\n").last("1h").domain("example.com").set(&mut headers)?;
        let sent = headers[header::SET_COOKIE].to_str()?.to_owned();
        assert_eq!(
            sent,
            "a=x%3B%20y%3D%C3%A9%0D%0A; Path=/; Domain=example.com; Max-Age=3600; SameSite=Lax; \
             Secure; HttpOnly"
        );
        assert!(Cookie::new("a", "").path("/\r\nx: y").set(&mut headers).is_err());

        let mut headers = HeaderMap::new();
        headers.append("cookie", HeaderValue::from_static("aa=1; b=\"2\""));
        headers.append("cookie", HeaderValue::from_static("a=x%3B%20y%3D%C3%A9%0D%0A"));
        let cookies = Cookies::of(&headers);
        assert_eq!(cookies.get("a").as_deref(), Some("x; y=é\r\n"));
        assert_eq!(cookies.get("b").as_deref(), Some("2"));
        assert_eq!(cookies.get("c"), None);
        Ok(())
    }
}
