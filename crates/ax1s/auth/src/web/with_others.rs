//! Leaving for another service, and coming back.

use super::Auth;
use crate::{
    Away, Back, Came,
    secret::{encode, sha256},
};
use ax1s_core::Result;
use ax1s_http::{
    Cookie, Cookies, Form, FromParts, FromRequest, IntoResponse, Method, Needs, Query, Redirect,
    Request, Response, SameSite, Use,
};

/// One for each time someone leaves, so that two tabs do not disturb each other.
fn name(state: &str) -> String {
    format!("away-{}", &encode(&sha256(state))[..12])
}

/// Sends them there, and keeps the state in a cookie.
impl IntoResponse for Away {
    fn into_response(self) -> Response {
        let local = self.url.contains("redirect_uri=http%3A%2F%2F");
        let mut cookie =
            Cookie::new(name(self.state.show()), self.state.show()).last("15m").secure(!local);
        if self.form {
            cookie = cookie.same_site(SameSite::None).secure(true);
        }
        (cookie, Redirect::to(&self.url)).into_response()
    }
}

/// Reads what they come back with, and asks the other service who it is.
impl FromRequest for Came {
    async fn from_request(req: Request) -> Result<Self> {
        let (mut parts, body) = req.into_parts();
        let Use(auth) = Use::<Auth>::from_parts(&mut parts).await?;
        let headers = parts.headers.clone();
        let form = parts.method == Method::POST;
        let req = Request::from_parts(parts, body);
        let back: Back = match form {
            true => <Form<Back> as FromRequest>::from_request(req).await?.0,
            false => Query::<Back>::from_parts(&mut req.into_parts().0).await?.0,
        };
        let state = back.state.as_deref().unwrap_or_default();
        let cookie = Cookies::find(&headers, &name(state)).unwrap_or_default().into_owned();
        auth.oauth.finish(back, &cookie).await
    }

    fn needs(needs: &mut Needs) {
        needs.add::<Auth>();
    }
}
