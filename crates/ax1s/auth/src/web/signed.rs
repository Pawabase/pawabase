//! Answers that sign someone in or out.

use super::{Auth, Halfway};
use crate::{Grants, Secret, Session};
use ax1s_core::Result;
use ax1s_http::{Cookie, IntoResponse, Json, Response, header};
use serde::Serialize;
use serde_json::{Value, json};
use std::pin::Pin;

/// Someone who is about to be signed in. It happens with `.await`.
#[must_use = "nobody is signed in before you .await it"]
pub struct SignIn {
    pub(super) auth: Auth,
    pub(super) session: Session,
    pub(super) second: Option<bool>,
}

impl SignIn {
    /// What they may do: kept with the session, so that no request has to look for it.
    pub fn grants(mut self, may: impl Into<Grants>) -> Self {
        self.session.grants = may.into();
        self
    }

    /// Keeps something of yours with the session.
    pub fn keep(mut self, name: &str, value: impl Into<Value>) -> Self {
        self.session.data.insert(name.into(), value.into());
        self
    }

    /// Whether they have to show a second proof. Without this, those who have an authenticator
    /// app do. Say it yourself for those who have a security key, or get a code.
    pub fn second(mut self, needed: bool) -> Self {
        self.second = Some(needed);
        self
    }
}

impl IntoFuture for SignIn {
    type Output = Result<SignedIn>;
    type IntoFuture = Pin<Box<dyn Future<Output = Self::Output> + Send>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(async move {
            let Self { auth, mut session, second } = self;
            session.pending = !session.two()
                && match second {
                    Some(second) => second,
                    None => auth.totp.on(&session.user).await?,
                };
            let (session, token) = auth.sessions.start(session).await?;
            Ok(SignedIn::new(&auth, session, token))
        })
    }
}

/// Someone is signed in. As an answer, it sets the cookie, and says
/// `{ "user": …, "second": false }`. With `second`, they still have to show a second proof.
#[derive(Debug)]
#[must_use = "return it, or they never get their token"]
pub struct SignedIn {
    session: Session,
    token: Secret,
    cookie: Option<Cookie>,
    body: Option<Value>,
}

impl SignedIn {
    pub(super) fn new(auth: &Auth, session: Session, token: Secret) -> Self {
        let cookie = Some(auth.site.cookie(token.show()));
        Self { session, token, cookie, body: None }
    }

    /// Their session.
    pub fn session(&self) -> &Session {
        &self.session
    }

    /// The token, for an app that keeps it itself. It works as `Authorization: Bearer …`.
    pub fn token(&self) -> &Secret {
        &self.token
    }

    /// Whether they still have to show a second proof.
    pub fn second(&self) -> bool {
        self.session.pending
    }

    /// Answers with the token in the body, and sets no cookie: for apps on a phone. In a browser,
    /// the cookie is safer, since scripts cannot read it.
    pub fn as_token(mut self) -> Self {
        self.cookie = None;
        self
    }

    /// Answers with this instead.
    pub fn with(mut self, body: &impl Serialize) -> Result<Self> {
        self.body = Some(serde_json::to_value(body)?);
        Ok(self)
    }

    /// Answers with a page elsewhere instead.
    pub fn then(self, to: &str) -> Response {
        let next = ax1s_http::Redirect::to(to).into_response();
        self.on(next)
    }

    /// Sets the cookie on an answer that you have already.
    pub fn on(self, mut answer: Response) -> Response {
        let headers = answer.headers_mut();
        headers.insert(header::CACHE_CONTROL, header::HeaderValue::from_static("no-store"));
        match self.cookie.map(|cookie| cookie.set(headers)) {
            Some(Err(error)) => error.into_response(),
            _ => answer,
        }
    }
}

impl From<&Halfway> for Session {
    fn from(half: &Halfway) -> Self {
        (**half).clone()
    }
}

impl IntoResponse for SignedIn {
    fn into_response(mut self) -> Response {
        let body = self.body.take().unwrap_or_else(|| {
            let mut body = json!({ "user": self.session.user, "second": self.session.pending });
            if self.cookie.is_none() {
                body["token"] = self.token.show().into();
            }
            body
        });
        self.on(Json(body).into_response())
    }
}

/// Someone is signed out. As an answer, it removes the cookie.
#[derive(Debug)]
#[must_use = "return it, so that the cookie goes too"]
pub struct SignedOut(Cookie);

impl SignedOut {
    pub(super) fn new(auth: &Auth) -> Self {
        Self(auth.site.gone())
    }

    /// Answers with a page elsewhere.
    pub fn then(self, to: &str) -> Response {
        (self.0, ax1s_http::Redirect::to(to)).into_response()
    }
}

impl IntoResponse for SignedOut {
    fn into_response(self) -> Response {
        (self.0, ax1s_http::Status::NO_CONTENT).into_response()
    }
}
