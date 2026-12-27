//! An app that is ready to answer.

use crate::{Request, Response, connection::Connection, router::Router};
use std::sync::Arc;

/// An app that answers requests from inside the program, without a port. A clone is the same app.
///
/// For a server that asks itself something, or to put the app behind another one.
///
/// ```
/// use ax1s_http::{Axis, Request, Result, get, options};
///
/// # tokio::runtime::Builder::new_current_thread().build().unwrap().block_on(hello()).unwrap();
/// async fn hello() -> Result {
///     let app = Axis::new(options! { routes: [get("/", async || "Hello")] }).ready()?;
///     let answer = app.send(Request::default()).await;
///     assert_eq!(answer.into_body().bytes("1kb").await?, "Hello");
///     Ok(())
/// }
/// ```
#[derive(Clone)]
pub struct App(pub(crate) Arc<Router>);

impl App {
    /// Answers. What the request has in its extensions, a middleware can read and
    /// [`Given`](crate::Given) takes.
    pub async fn send(&self, req: Request) -> Response {
        self.0.answer(req, Arc::<Connection>::default()).await
    }
}
