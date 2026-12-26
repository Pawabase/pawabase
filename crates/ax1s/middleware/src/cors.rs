//! Which other sites may call this one from a browser.

use crate::vary::vary;
use ax1s_core::IntoDuration;
use ax1s_http::{
    Body, HeaderMap, HeaderName, HeaderValue, Method, Middleware, Next, Request, Response, Status,
    header,
};
use std::{fmt, sync::Arc};

/// Lets pages of other sites call your app. Nobody is allowed until you say who.
///
/// ```
/// use ax1s_middleware::Cors;
///
/// Cors::new().origin("https://example.com").credentials(); // one site, with cookies
/// Cors::new().any();                                       // everyone, without cookies
/// Cors::new().allow(|origin| origin.ends_with(".example.com")).max_age("1h");
/// ```
///
/// CORS only tells browsers what a page may do. It does not keep anyone else out.
#[derive(Clone)]
pub struct Cors {
    any: bool,
    origins: Vec<String>,
    allow: Option<Arc<Allow>>,
    methods: HeaderValue,
    headers: Option<HeaderValue>,
    expose: Option<HeaderValue>,
    credentials: bool,
    max_age: HeaderValue,
}

type Allow = dyn Fn(&str) -> bool + Send + Sync;

impl Cors {
    /// Allows no site yet. For those that you add: `GET`, `HEAD`, `POST`, `PUT`, `PATCH` and
    /// `DELETE`, with any request headers, remembered by the browser for an hour.
    pub fn new() -> Self {
        Self {
            any: false,
            origins: Vec::new(),
            allow: None,
            methods: HeaderValue::from_static("GET, HEAD, POST, PUT, PATCH, DELETE"),
            headers: None,
            expose: None,
            credentials: false,
            max_age: HeaderValue::from_static("3600"),
        }
    }

    /// Allows this site, as in `https://example.com` or `http://localhost:3000`. Can be used often.
    ///
    /// # Panics
    /// When it is not an origin, for example because a path or a `/` follows. Browsers never send
    /// those, so it would never match.
    #[track_caller]
    pub fn origin(mut self, origin: &str) -> Self {
        if origin == "*" {
            return self.any();
        }
        let host = origin
            .split_once("://")
            .map(|(_, host)| host)
            .unwrap_or_default();
        if host.is_empty() || host.contains(['/', '?', '#', '@', '*', ' ']) {
            panic!("{origin:?} is not an origin. Write it as \"https://example.com\".");
        }
        self.origins.push(origin.to_ascii_lowercase());
        self
    }

    /// Allows all of these sites.
    #[track_caller]
    pub fn origins<'a>(self, origins: impl IntoIterator<Item = &'a str>) -> Self {
        origins.into_iter().fold(self, Self::origin)
    }

    /// Allows every site.
    ///
    /// # Panics
    /// Together with [`credentials`](Cors::credentials): every site on the web could then act as
    /// whoever is signed in.
    #[track_caller]
    pub fn any(mut self) -> Self {
        self.any = true;
        self.refuse_any_with_credentials()
    }

    /// Allows every site for which this is true. Look at the whole end of the name:
    /// `ends_with(".example.com")`, not `ends_with("example.com")`, which `evilexample.com` passes.
    pub fn allow(mut self, check: impl Fn(&str) -> bool + Send + Sync + 'static) -> Self {
        self.allow = Some(Arc::new(check));
        self
    }

    /// The methods other sites may use.
    pub fn methods(mut self, methods: impl IntoIterator<Item = Method>) -> Self {
        let names: Vec<Method> = methods.into_iter().collect();
        self.methods = join(names.iter().map(Method::as_str));
        self
    }

    /// The request headers other sites may send. Without this, all of them.
    #[track_caller]
    pub fn headers<'a>(mut self, names: impl IntoIterator<Item = &'a str>) -> Self {
        self.headers = Some(join(names.into_iter().map(header_name)));
        self
    }

    /// The headers of your answers that pages may read, besides the few every page may.
    #[track_caller]
    pub fn expose<'a>(mut self, names: impl IntoIterator<Item = &'a str>) -> Self {
        self.expose = Some(join(names.into_iter().map(header_name)));
        self
    }

    /// Allows cookies and other sign-ins to be sent along.
    ///
    /// # Panics
    /// Together with [`any`](Cors::any).
    #[track_caller]
    pub fn credentials(mut self) -> Self {
        self.credentials = true;
        self.refuse_any_with_credentials()
    }

    /// How long a browser remembers what is allowed.
    #[track_caller]
    pub fn max_age(mut self, time: impl IntoDuration) -> Self {
        self.max_age = time.into_duration().as_secs().into();
        self
    }

    #[track_caller]
    fn refuse_any_with_credentials(self) -> Self {
        assert!(
            !(self.any && self.credentials),
            "Cors: `any()` and `credentials()` do not go together, because every site could then \
             act as whoever is signed in. Name the sites with `origin(..)`."
        );
        self
    }

    fn allows(&self, origin: &HeaderValue) -> bool {
        let Ok(origin) = origin.to_str() else {
            return false;
        };
        self.any
            || self.origins.iter().any(|allowed| allowed == origin)
            || self.allow.as_ref().is_some_and(|allow| allow(origin))
    }

    /// What every answer says, to preflights and to real requests.
    fn write(&self, headers: &mut HeaderMap, origin: Option<&HeaderValue>) -> bool {
        // Any site gets the same answer, so caches may keep one for all of them.
        if !self.any {
            vary(headers, "origin");
        }
        // What a handler says itself would only mix with this.
        headers.remove(header::ACCESS_CONTROL_ALLOW_ORIGIN);
        headers.remove(header::ACCESS_CONTROL_ALLOW_CREDENTIALS);
        let Some(origin) = origin.filter(|origin| self.allows(origin)) else {
            return false;
        };
        let origin = if self.any {
            HeaderValue::from_static("*")
        } else {
            origin.clone()
        };
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, origin);
        if self.credentials {
            let yes = HeaderValue::from_static("true");
            headers.insert(header::ACCESS_CONTROL_ALLOW_CREDENTIALS, yes);
        }
        true
    }

    /// Answers the question a browser asks before the real request.
    fn preflight(&self, req: &Request, origin: Option<&HeaderValue>) -> Response {
        let mut response = Response::new(Body::empty());
        *response.status_mut() = Status::NO_CONTENT;
        let headers = response.headers_mut();
        let allowed = self.write(headers, origin);
        let asked = req.headers().get(header::ACCESS_CONTROL_REQUEST_HEADERS);
        if self.headers.is_none() {
            vary(headers, "access-control-request-headers");
        }
        if allowed {
            headers.insert(header::ACCESS_CONTROL_ALLOW_METHODS, self.methods.clone());
            headers.insert(header::ACCESS_CONTROL_MAX_AGE, self.max_age.clone());
            if let Some(names) = self.headers.as_ref().or(asked) {
                headers.insert(header::ACCESS_CONTROL_ALLOW_HEADERS, names.clone());
            }
        }
        response
    }
}

impl Middleware for Cors {
    async fn call(&self, req: Request, next: Next) -> Response {
        let origin = req.headers().get(header::ORIGIN).cloned();
        let asks = req
            .headers()
            .contains_key(header::ACCESS_CONTROL_REQUEST_METHOD);
        if req.method() == Method::OPTIONS && origin.is_some() && asks {
            return self.preflight(&req, origin.as_ref());
        }
        let mut response = next.run(req).await;
        let headers = response.headers_mut();
        if self.write(headers, origin.as_ref())
            && let Some(names) = &self.expose
        {
            headers.insert(header::ACCESS_CONTROL_EXPOSE_HEADERS, names.clone());
        }
        response
    }
}

impl Default for Cors {
    fn default() -> Self {
        Self::new()
    }
}

impl fmt::Debug for Cors {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Cors")
            .field("any", &self.any)
            .field("origins", &self.origins)
            .field("credentials", &self.credentials)
            .finish_non_exhaustive()
    }
}

#[track_caller]
fn header_name(name: &str) -> &str {
    assert!(
        name.parse::<HeaderName>().is_ok(),
        "{name:?} is not a header name."
    );
    name
}

fn join<'a>(names: impl Iterator<Item = &'a str>) -> HeaderValue {
    let list = names.collect::<Vec<_>>().join(", ");
    // Names of methods and headers are always fine in a header.
    HeaderValue::from_str(&list).unwrap_or(HeaderValue::from_static(""))
}
