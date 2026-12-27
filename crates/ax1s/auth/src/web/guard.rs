//! In front of many routes at once.

use super::{Auth, who::who};
use ax1s_core::{Error, IntoDuration, Result};
use ax1s_http::{IntoResponse, Middleware, Next, Request, RequestExt, Response};
use std::time::Duration;

/// Lets in who is signed in, in front of a group of routes.
///
/// ```
/// use ax1s_auth::Guard;
/// use ax1s_http::{get, routes};
///
/// #[get("/users")]
/// async fn users() -> &'static str { "…" }
///
/// let admin = routes![users].wrap(Guard::can("admin:*").two());
/// ```
///
/// It uses the [`Auth`] that the app shares.
#[derive(Debug, Clone, Default)]
pub struct Guard {
    can: Option<String>,
    two: bool,
    fresh: Option<Duration>,
}

impl Guard {
    /// Whoever is signed in.
    pub fn user() -> Self {
        Self::default()
    }

    /// Who may do this.
    pub fn can(what: &str) -> Self {
        Self { can: Some(what.into()), ..Self::default() }
    }

    /// And showed two kinds of proof.
    pub fn two(mut self) -> Self {
        self.two = true;
        self
    }

    /// And showed who they are in this time.
    #[track_caller]
    pub fn fresh(mut self, time: impl IntoDuration) -> Self {
        self.fresh = Some(time.into_duration());
        self
    }

    async fn look(&self, req: Request) -> Result<Request> {
        let auth = req.shared::<Auth>().cloned().ok_or_else(|| {
            Error::internal("Guard needs an Auth: add it to `share` in the options of the app.")
        })?;
        let (mut parts, body) = req.into_parts();
        let who = who(&auth, &parts).await?;
        if let Some(what) = &self.can {
            who.need(what)?;
        }
        if self.two {
            who.two()?;
        }
        if let Some(time) = self.fresh {
            who.fresh(time)?;
        }
        parts.extensions.insert(who);
        Ok(Request::from_parts(parts, body))
    }
}

impl Middleware for Guard {
    async fn call(&self, req: Request, next: Next) -> Response {
        match self.look(req).await {
            Ok(req) => next.run(req).await,
            Err(error) => error.into_response(),
        }
    }
}
