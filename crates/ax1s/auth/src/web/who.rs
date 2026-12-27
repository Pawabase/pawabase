//! Who is asking.

use super::Auth;
use crate::{ApiKey, Claims, Grants, Session, Sessions};
use ax1s_core::{Error, IntoDuration, Result};
use ax1s_http::{Cookies, FromParts, HeaderMap, Needs, Parts, Use, header};
use std::{ops::Deref, str::FromStr, sync::Arc};

/// Who is asking: an argument for routes. Without it being clear, the answer is a 401 and your
/// code does not run. `Option<Who>` is for routes that anyone can use.
///
/// ```
/// use ax1s_auth::Who;
/// use ax1s_core::Result;
/// use ax1s_http::{delete, get};
///
/// #[get("/me")]
/// async fn me(who: Who) -> String {
///     who.id().into()
/// }
///
/// #[delete("/account")]
/// async fn delete_account(who: Who) -> Result<()> {
///     who.need("account:delete")?; // may they?
///     who.fresh("10m")?; // did they show who they are just now?
///     let id: i64 = who.parse()?;
///     // …
/// #   let _ = id;
///     Ok(())
/// }
/// ```
///
/// They come with the cookie, or with `Authorization: Bearer …` and the token of a session, a
/// signed token or an API key. An API key can also be in `X-Api-Key`.
#[derive(Debug, Clone)]
pub struct Who(Arc<Inner>);

#[derive(Debug)]
struct Inner {
    by: By,
    grants: Grants,
}

/// What someone came with.
#[derive(Debug, Clone)]
#[non_exhaustive]
pub enum By {
    /// Signed in.
    Session(Session),
    /// An API key.
    Key(ApiKey),
    /// A signed token.
    Token(Claims),
}

impl Who {
    fn new(by: By) -> Self {
        let grants = match &by {
            By::Session(session) => session.grants.clone(),
            By::Key(key) => key.grants.clone(),
            By::Token(claims) => Grants::from(claims.scope.split_whitespace()),
        };
        Self(Arc::new(Inner { by, grants }))
    }

    /// The id of the user.
    pub fn id(&self) -> &str {
        match &self.0.by {
            By::Session(session) => &session.user,
            By::Key(key) => &key.user,
            By::Token(claims) => &claims.sub,
        }
    }

    /// The id as your number or `Id`.
    pub fn parse<T: FromStr>(&self) -> Result<T> {
        self.id().parse().map_err(|_| Error::unauthorized("Sign in again."))
    }

    /// What they came with.
    pub fn by(&self) -> &By {
        &self.0.by
    }

    /// What they may do.
    pub fn grants(&self) -> &Grants {
        &self.0.grants
    }

    /// Whether they may do this.
    pub fn can(&self, what: &str) -> bool {
        self.0.grants.allow(what)
    }

    /// A 403 when they may not do this.
    pub fn need(&self, what: &str) -> Result {
        match self.can(what) {
            true => Ok(()),
            false => Err(Error::forbidden("You may not do this.").code("not_allowed")),
        }
    }

    /// Their session. An API key and a signed token have none.
    pub fn session(&self) -> Result<&Session> {
        match &self.0.by {
            By::Session(session) => Ok(session),
            _ => Err(Error::forbidden("Sign in for this.").code("needs_session")),
        }
    }

    /// A 403 with the code `prove_again` unless they showed who they are in this time. Ask for
    /// their password or passkey then, and call [`Auth::prove`].
    #[track_caller]
    pub fn fresh(&self, time: impl IntoDuration) -> Result {
        let time = time.into_duration();
        match self.session()?.fresh(time) {
            true => Ok(()),
            false => Err(Error::forbidden("Show again that it is you.").code("prove_again")),
        }
    }

    /// A 403 with the code `prove_more` unless they showed two kinds of proof.
    pub fn two(&self) -> Result {
        match self.session()?.two() {
            true => Ok(()),
            false => Err(Error::forbidden("This needs a second proof.").code("prove_more")),
        }
    }

    /// Who of your team this really is, when they act as a user.
    pub fn actor(&self) -> Option<&str> {
        self.session().ok()?.actor.as_deref()
    }
}

/// Someone who showed a password, and still has to show a second proof: an argument for the
/// routes that ask for it. It is their [`Session`].
#[derive(Debug, Clone)]
pub struct Halfway(Session);

impl Deref for Halfway {
    type Target = Session;

    fn deref(&self) -> &Session {
        &self.0
    }
}

fn nobody() -> Error {
    Error::unauthorized("Sign in first.").code("sign_in")
}

/// What stands after `Bearer`. A header that says something else counts for nothing.
fn bearer(headers: &HeaderMap) -> Option<&str> {
    let (scheme, token) = headers.get(header::AUTHORIZATION)?.to_str().ok()?.split_once(' ')?;
    scheme.eq_ignore_ascii_case("bearer").then(|| token.trim())
}

/// A session, from its token in the header or in the cookie.
async fn session(auth: &Auth, parts: &Parts) -> Result<Session> {
    let found = match bearer(&parts.headers) {
        Some(token) => auth.sessions.find(token).await?,
        None => {
            let token = Cookies::find(&parts.headers, &auth.site.cookie).ok_or_else(nobody)?;
            if !auth.site.trusts(parts) {
                return Err(Error::forbidden("This came from another site.").code("other_site"));
            }
            auth.sessions.find(&token).await?
        }
    };
    found.ok_or_else(nobody)
}

pub(super) async fn who(auth: &Auth, parts: &Parts) -> Result<Who> {
    // A middleware may have asked already.
    if let Some(who) = parts.extensions.get::<Who>() {
        return Ok(who.clone());
    }
    let key = parts.headers.get("x-api-key").and_then(|value| value.to_str().ok());
    if let Some(token) = bearer(&parts.headers).or(key) {
        if auth.keys.is(token) {
            return Ok(Who::new(By::Key(auth.keys.check(token).await?)));
        }
        if !Sessions::is(token) {
            return Ok(Who::new(By::Token(auth.tokens.check(token)?)));
        }
    }
    let session = session(auth, parts).await?;
    if session.pending {
        return Err(Error::unauthorized("Show a second proof first.").code("second_proof"));
    }
    Ok(Who::new(By::Session(session)))
}

impl FromParts for Who {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let Use(auth) = Use::<Auth>::from_parts(parts).await?;
        let who = who(&auth, parts).await?;
        parts.extensions.insert(who.clone());
        Ok(who)
    }

    fn needs(needs: &mut Needs) {
        needs.add::<Auth>();
    }
}

impl FromParts for Halfway {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let Use(auth) = Use::<Auth>::from_parts(parts).await?;
        let session = session(&auth, parts).await?;
        match session.pending {
            true => Ok(Self(session)),
            false => Err(Error::conflict("You are signed in already.").code("signed_in")),
        }
    }

    fn needs(needs: &mut Needs) {
        needs.add::<Auth>();
    }
}
