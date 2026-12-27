//! The app, and how it runs.

use crate::{App, Listener, Options, Result, TestApp, router::Router, serve};
use std::sync::Arc;
use tokio::net::{TcpListener, ToSocketAddrs};

/// An app. Say what it is made of, and let it listen.
///
/// ```no_run
/// use ax1s_http::{Axis, Result, get, options};
///
/// #[get("/")]
/// async fn home() -> &'static str { "Hello" }
///
/// #[tokio::main]
/// async fn main() -> Result {
///     Axis::new(options! {
///         routes: [home],
///         max_body: "5mb",
///         drain: "30s",
///     })
///     .listen("0.0.0.0:3000")
///     .await
/// }
/// ```
#[must_use]
pub struct Axis(Options);

impl Axis {
    /// An app made of this. Write it with [`options!`](crate::options).
    pub fn new(options: Options) -> Self {
        Self(options)
    }

    /// Listens until the program is asked to stop, with Ctrl-C or SIGTERM. Open requests may
    /// finish.
    pub async fn listen(self, address: impl ToSocketAddrs) -> Result {
        self.serve(TcpListener::bind(address).await?).await
    }

    /// Like [`Axis::listen`], on a port that is open already, or a Unix socket.
    pub async fn serve(self, listener: impl Listener) -> Result {
        self.serve_until(listener, serve::asked_to_stop()).await
    }

    /// Like [`Axis::serve`], until something of your own happens.
    pub async fn serve_until(
        self,
        listener: impl Listener,
        stop: impl Future<Output = ()> + Send,
    ) -> Result {
        let settings = self.0.settings;
        #[cfg(feature = "tls")]
        let secure = self.0.tls.clone();
        #[cfg(not(feature = "tls"))]
        let secure = ();
        serve::run(self.build()?, listener, settings, secure, stop).await
    }

    /// The app without a port, for asking it from inside the program. Bodies have no limit here but
    /// that of [`Routes::max_body`](crate::Routes::max_body): what comes from inside is ours.
    pub fn ready(self) -> Result<App> {
        Ok(App(Arc::new(self.build()?)))
    }

    /// The app without a port, for tests.
    ///
    /// # Panics
    /// When the app could not start either: a route is there twice, or something it needs is not
    /// shared.
    #[track_caller]
    pub fn test(self) -> TestApp {
        let most = self.0.settings.max_body;
        match self.build() {
            Ok(router) => TestApp::new(router, most),
            Err(error) => panic!("{error}"),
        }
    }

    fn build(self) -> Result<Router> {
        Router::new(self.0.routes, self.0.shared, self.0.fallback)
    }
}
