//! What the server knows about a request besides the request itself.

use crate::{Request, shared::Shared};
use http::request::Parts;
use smallvec::SmallVec;
use std::{
    net::{IpAddr, SocketAddr},
    sync::Arc,
};

/// Kept with each request. One value, so it costs one insert.
#[derive(Clone)]
pub(crate) struct Context {
    pub shared: Arc<Shared>,
    pub peer: Option<SocketAddr>,
    pub route: Option<Arc<Pattern>>,
    /// Where in the path each parameter stands, in the order of the route's names.
    pub params: SmallVec<[(u32, u32); 4]>,
}

/// A route as it was written, and the names in it.
pub(crate) struct Pattern {
    pub text: String,
    pub names: Vec<String>,
}

/// Short ways to what is asked most, on every [`Request`].
pub trait RequestExt {
    /// A header, when it is there and is text.
    fn header(&self, name: &str) -> Option<&str>;

    /// The address on the other end of the connection. Behind a proxy, that is the proxy.
    fn ip(&self) -> Option<IpAddr>;

    /// The route that was found, as it was written: `/users/{id}`.
    fn route(&self) -> Option<&str>;

    /// Something given to the app with [`App::with`](crate::App::with).
    fn shared<T: Send + Sync + 'static>(&self) -> Option<&T>;

    /// Gives something to what comes next. Handlers take it with [`Given`](crate::Given).
    fn give<T: Clone + Send + Sync + 'static>(&mut self, value: T);
}

impl RequestExt for Request {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers().get(name)?.to_str().ok()
    }

    fn ip(&self) -> Option<IpAddr> {
        Some(self.extensions().get::<Context>()?.peer?.ip())
    }

    fn route(&self) -> Option<&str> {
        Some(&self.extensions().get::<Context>()?.route.as_ref()?.text)
    }

    fn shared<T: Send + Sync + 'static>(&self) -> Option<&T> {
        self.extensions().get::<Context>()?.shared.get()
    }

    fn give<T: Clone + Send + Sync + 'static>(&mut self, value: T) {
        self.extensions_mut().insert(value);
    }
}

pub(crate) fn of(parts: &Parts) -> Option<&Context> {
    parts.extensions.get()
}
