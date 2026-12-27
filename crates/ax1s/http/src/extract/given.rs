//! What a middleware gave, and who is asking.

use super::FromParts;
use crate::{Error, OrError, Result, context, shared::short};
use http::request::Parts;
use std::net::SocketAddr;

/// What a middleware gave with [`RequestExt::give`](crate::RequestExt::give).
///
/// ```
/// use ax1s_http::{Given, Next, Request, RequestExt, Response, get, routes};
///
/// #[derive(Clone)]
/// struct User(String);
///
/// async fn sign_in(mut req: Request, next: Next) -> Response {
///     req.give(User("Ada".into()));
///     next.run(req).await
/// }
///
/// #[get("/me")]
/// async fn me(Given(user): Given<User>) -> String {
///     user.0
/// }
///
/// let mine = routes![me].wrap(sign_in);
/// ```
#[derive(Debug, Clone, Copy)]
pub struct Given<T>(pub T);

impl<T: Clone + Send + Sync + 'static> FromParts for Given<T> {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let given = parts.extensions.get::<T>().cloned().map(Given);
        given.ok_or_else(|| {
            let name = short(std::any::type_name::<T>());
            Error::internal(format!("This route needs a {name}, and no middleware gave it one."))
        })
    }
}

/// The address on the other end of the connection. Behind a proxy, that is the proxy.
#[derive(Debug, Clone, Copy)]
pub struct Peer(pub SocketAddr);

impl FromParts for Peer {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let peer = context::of(parts).and_then(|context| context.connection.peer);
        peer.map(Peer).or_invalid("This request did not come over a network.")
    }
}
