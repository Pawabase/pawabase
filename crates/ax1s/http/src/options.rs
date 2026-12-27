//! What an app is made of.

use crate::{
    Handler, Middleware, Routes,
    handler::{Endpoint, Known},
    shared::Shared,
};
use ax1s_core::{IntoDuration, IntoSize};
use std::{marker::PhantomData, sync::Arc, time::Duration};

/// What an app is made of. [`options!`](crate::options) writes it, and says what each means.
#[derive(Clone)]
#[must_use]
pub struct Options {
    pub(crate) routes: Routes,
    pub(crate) shared: Shared,
    pub(crate) fallback: Option<Arc<dyn Endpoint>>,
    pub(crate) settings: Settings,
    #[cfg(feature = "tls")]
    pub(crate) tls: Option<crate::Tls>,
}

#[derive(Clone, Copy)]
pub(crate) struct Settings {
    pub max_body: usize,
    pub drain: Duration,
    pub header_wait: Duration,
    pub connections: usize,
}

impl Default for Options {
    fn default() -> Self {
        Self::new()
    }
}

impl Options {
    /// Nothing yet.
    pub fn new() -> Self {
        Self {
            routes: Routes::new(),
            shared: Shared::default(),
            fallback: None,
            settings: Settings {
                max_body: 2 << 20,
                drain: Duration::from_secs(30),
                header_wait: Duration::from_secs(15),
                connections: 50_000,
            },
            #[cfg(feature = "tls")]
            tls: None,
        }
    }

    /// Adds routes.
    pub fn routes(mut self, routes: Routes) -> Self {
        self.routes = self.routes.and(routes);
        self
    }

    /// Adds routes under a path.
    pub fn group(mut self, path: &str, routes: Routes) -> Self {
        self.routes = self.routes.at(path, routes);
        self
    }

    /// Lets every route have this. One of each type.
    pub fn share<T: Clone + Send + Sync + 'static>(mut self, value: T) -> Self {
        self.shared.insert(value);
        self
    }

    /// Adds what other options have: their routes, with what wraps them, and what they share. The
    /// rest of them, such as a limit, is for the app to say.
    ///
    /// So a part of an app can bring all it needs:
    ///
    /// ```
    /// use ax1s_http::{Axis, Options, get, options};
    ///
    /// #[derive(Clone)]
    /// struct Shelf(u32);
    ///
    /// #[get("/books")]
    /// async fn books(shelf: Shelf) -> String { format!("{} books", shelf.0) }
    ///
    /// fn library() -> Options {
    ///     options! { routes: [books], share: [Shelf(3)] }
    /// }
    ///
    /// let app = Axis::new(options! { with: [library()] });
    /// # app.test();
    /// ```
    pub fn with(mut self, other: Options) -> Self {
        self.routes = self.routes.and(other.routes);
        self.shared.join(other.shared);
        self
    }

    /// Speaks HTTPS.
    #[cfg(feature = "tls")]
    pub fn tls(mut self, tls: crate::Tls) -> Self {
        self.tls = Some(tls);
        self
    }

    /// Wraps everything, also what is not found. The first is the outermost: it sees the request
    /// first and the answer last.
    pub fn wrap(mut self, middleware: impl Middleware) -> Self {
        self.routes = self.routes.wrap(middleware);
        self
    }

    /// Answers what no route does.
    pub fn fallback<A: 'static>(mut self, handler: impl Handler<A>) -> Self {
        self.fallback = Some(Arc::new(Known(handler, PhantomData)));
        self
    }

    /// The largest body it takes. 2 MB, unless you say otherwise.
    pub fn max_body(mut self, size: impl IntoSize) -> Self {
        self.settings.max_body = size.into_size();
        self
    }

    /// The most connections at once. More have to wait. 50,000, unless you say otherwise.
    pub fn max_connections(mut self, most: usize) -> Self {
        self.settings.connections = most.max(1);
        self
    }

    /// How long open requests may take to finish when the app stops. 30 seconds, unless you say
    /// otherwise.
    pub fn drain(mut self, time: impl IntoDuration) -> Self {
        self.settings.drain = time.into_duration();
        self
    }
}
