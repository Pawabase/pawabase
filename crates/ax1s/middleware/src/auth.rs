//! One password or token in front of everything. For users, write your own middleware.

use ax1s_core::Error;
use ax1s_http::{HeaderValue, IntoResponse, Middleware, Next, Request, Response, header};
use std::hint::black_box;

/// Lets in who knows a name and a password. Browsers ask for them.
///
/// Good for a page that only your team opens. Use it with HTTPS: the password is sent as it is.
///
/// ```
/// # use ax1s_http::App; use ax1s_middleware::Basic;
/// let admin = App::new().wrap(Basic::new("admin", "correct horse battery staple"));
/// ```
#[derive(Clone)]
pub struct Basic(String);

/// Lets in who sends `Authorization: Bearer <token>`. For one server that calls another.
///
/// ```
/// # use ax1s_http::App; use ax1s_middleware::Bearer;
/// let internal = App::new().wrap(Bearer::new("a-long-random-token"));
/// ```
#[derive(Clone)]
pub struct Bearer(String);

impl Basic {
    /// # Panics
    /// When the password is empty, or the name has a colon in it.
    #[track_caller]
    pub fn new(name: &str, password: &str) -> Self {
        assert!(!password.is_empty(), "Basic::new needs a password.");
        assert!(
            !name.contains(':'),
            "The name for Basic::new cannot have a colon in it."
        );
        Self(base64(format!("{name}:{password}").as_bytes()))
    }
}

impl Bearer {
    /// # Panics
    /// When the token is empty.
    #[track_caller]
    pub fn new(token: impl Into<String>) -> Self {
        let token = token.into();
        assert!(!token.trim().is_empty(), "Bearer::new needs a token.");
        Self(token)
    }
}

impl Middleware for Basic {
    async fn call(&self, req: Request, next: Next) -> Response {
        if sent(&req, "basic").is_some_and(|sent| same(sent, self.0.as_bytes())) {
            return next.run(req).await;
        }
        refuse(r#"Basic realm="Sign in", charset="UTF-8""#)
    }
}

impl Middleware for Bearer {
    async fn call(&self, req: Request, next: Next) -> Response {
        if sent(&req, "bearer").is_some_and(|sent| same(sent, self.0.as_bytes())) {
            return next.run(req).await;
        }
        refuse("Bearer")
    }
}

fn refuse(how: &'static str) -> Response {
    let mut response = Error::unauthorized("Sign in first.").into_response();
    response
        .headers_mut()
        .insert(header::WWW_AUTHENTICATE, HeaderValue::from_static(how));
    response
}

/// What stands after the scheme in `Authorization`.
fn sent<'a>(req: &'a Request, scheme: &str) -> Option<&'a [u8]> {
    let value = req.headers().get(header::AUTHORIZATION)?.as_bytes();
    let space = value.iter().position(|byte| *byte == b' ')?;
    value[..space]
        .eq_ignore_ascii_case(scheme.as_bytes())
        .then(|| value[space..].trim_ascii())
}

/// Takes the same time wherever the first difference is, so that nobody can guess letter by letter.
fn same(sent: &[u8], wanted: &[u8]) -> bool {
    let differences = sent
        .iter()
        .zip(wanted)
        .fold(0, |all, (a, b)| black_box(all | (a ^ b)));
    sent.len() == wanted.len() && differences == 0
}

fn base64(bytes: &[u8]) -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut text = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let byte = |i: usize| u32::from(chunk.get(i).copied().unwrap_or(0));
        let bits = byte(0) << 16 | byte(1) << 8 | byte(2);
        for i in 0..4 {
            let letter = LETTERS[(bits >> (18 - 6 * i)) as usize & 63] as char;
            text.push(if i <= chunk.len() { letter } else { '=' });
        }
    }
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_is_the_usual_one() {
        for (text, wanted) in [
            ("f", "Zg=="),
            ("fo", "Zm8="),
            ("foo", "Zm9v"),
            ("é>?", "w6k+Pw=="),
        ] {
            assert_eq!(base64(text.as_bytes()), wanted);
        }
    }
}
