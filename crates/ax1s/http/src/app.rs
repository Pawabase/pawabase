//! The app: routes, what they share, and how it runs.

use crate::{
    Handler, Middleware, Result, Routes, TestApp,
    handler::{Endpoint, Known},
    router::Router,
    routes::methods,
    serve,
    shared::Shared,
};
use ax1s_core::{IntoDuration, IntoSize};
use http::Method;
use std::{marker::PhantomData, sync::Arc, time::Duration};
use tokio::net::{TcpListener, ToSocketAddrs};

/// An app. Give it routes and what they need, and let it listen.
///
/// ```no_run
/// # async fn example() -> ax1s_http::Result {
/// use ax1s_http::{App, Status};
///
/// App::new()
///     .get("/", async || "Hello")
///     .fallback(async || (Status::NOT_FOUND, "Nothing here"))
///     .max_body("5mb")
///     .drain("30s")
///     .listen("0.0.0.0:3000")
///     .await
/// # }
/// ```
#[must_use]
pub struct App {
    routes: Routes,
    shared: Shared,
    fallback: Option<Arc<dyn Endpoint>>,
    pub(crate) settings: Settings,
}

#[derive(Clone, Copy)]
pub(crate) struct Settings {
    pub max_body: usize,
    pub drain: Duration,
    pub header_wait: Duration,
    pub connections: usize,
}

impl Default for App {
    fn default() -> Self {
        Self::new()
    }
}

impl App {
    /// An app without routes.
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
        }
    }

    methods! {
        get GET;
        post POST;
        put PUT;
        patch PATCH;
        delete DELETE;
        head HEAD;
        options OPTIONS;
    }

    /// Answers any method you name.
    pub fn route<A: 'static>(
        mut self,
        method: Method,
        path: &str,
        handler: impl Handler<A>,
    ) -> Self {
        self.routes = self.routes.route(method, path, handler);
        self
    }

    /// Puts the routes of another file under a path.
    pub fn at(mut self, path: &str, routes: Routes) -> Self {
        self.routes = self.routes.at(path, routes);
        self
    }

    /// Gives handlers something to [`Use`](crate::Use), such as a database. One for each type.
    pub fn with<T: Clone + Send + Sync + 'static>(mut self, value: T) -> Self {
        self.shared.insert(value);
        self
    }

    /// Wraps everything, also what is not found, wherever this stands among the routes. The first
    /// is the outermost: it sees the request first and the answer last.
    pub fn wrap(mut self, middleware: impl Middleware) -> Self {
        self.routes = self.routes.wrap(middleware);
        self
    }

    /// Answers what no route does. It cannot [`Use`](crate::Use) what the app was not given.
    pub fn fallback<A: 'static>(mut self, handler: impl Handler<A>) -> Self {
        self.fallback = Some(Arc::new(Known(handler, PhantomData)));
        self
    }

    /// The largest body it takes. 2 MB, unless you say otherwise.
    pub fn max_body(mut self, size: impl IntoSize) -> Self {
        self.settings.max_body = size.into_size();
        self
    }

    /// How long open requests may take to finish when the app stops. 30 seconds, unless you say
    /// otherwise.
    pub fn drain(mut self, time: impl IntoDuration) -> Self {
        self.settings.drain = time.into_duration();
        self
    }

    /// The most connections at once. More have to wait. 50,000, unless you say otherwise.
    pub fn max_connections(mut self, most: usize) -> Self {
        self.settings.connections = most.max(1);
        self
    }

    /// Listens until the program is asked to stop, with Ctrl-C or SIGTERM. Open requests may
    /// finish.
    pub async fn listen(self, address: impl ToSocketAddrs) -> Result {
        self.serve(TcpListener::bind(address).await?).await
    }

    /// Like [`App::listen`], on a port that is open already.
    pub async fn serve(self, listener: TcpListener) -> Result {
        self.serve_until(listener, serve::asked_to_stop()).await
    }

    /// Like [`App::serve`], until something of your own happens.
    pub async fn serve_until(
        self,
        listener: TcpListener,
        stop: impl Future<Output = ()> + Send,
    ) -> Result {
        let settings = self.settings;
        serve::run(self.build()?, listener, settings, stop).await
    }

    /// The app without a port, for tests.
    ///
    /// # Panics
    /// When the app could not start either: a route is there twice, or something it needs was not
    /// given.
    #[track_caller]
    pub fn test(self) -> TestApp {
        let most = self.settings.max_body;
        match self.build() {
            Ok(router) => TestApp::new(router, most),
            Err(error) => panic!("{error}"),
        }
    }

    fn build(self) -> Result<Router> {
        Router::new(self.routes, self.shared, self.fallback)
    }
}
