//! A small, fast HTTP server. Say what you need as arguments, and return what you have.
//!
//! ```no_run
//! use ax1s_http::{Axis, Result, get, options};
//!
//! #[get("/hello/{name}")]
//! async fn hello(name: String) -> String {
//!     format!("Hello, {name}")
//! }
//!
//! #[tokio::main]
//! async fn main() -> Result {
//!     Axis::new(options! { routes: [hello] }).listen("127.0.0.1:3000").await
//! }
//! ```
//!
//! What an argument is decides where it comes from:
//!
//! - its name is in the path: from there
//! - a number, text, or anything else that is [`Simple`]: from after the `?`
//! - a struct with `#[derive(Input)]`: from the body, as JSON, and checked
//! - [`HeaderMap`], [`Body`], [`Given`], … or your own [`FromParts`]: what it says
//! - anything else, such as a database: from what the app shares
//!
//! And whatever you return becomes the answer: text is text, a struct is JSON, nothing is a 204,
//! `None` is a 404, and an [`Error`] has the status of its kind.
//!
//! [`Request`] and [`Response`] are those of the `http` crate, so everything else in Rust that
//! speaks `http` fits.

mod answer;
mod app;
mod axis;
mod body;
mod chain;
mod connection;
mod context;
mod cookie;
mod extract;
#[cfg(feature = "folder")]
mod folder;
mod handler;
mod json;
mod listener;
#[cfg(feature = "multipart")]
mod multipart;
mod options;
#[allow(missing_docs)]
mod pick;
mod router;
mod routes;
mod serve;
mod shared;
mod test;
#[cfg(feature = "tls")]
mod tls;

pub use answer::{Event, Failed, Html, IntoEvent, IntoResponse, Redirect, Sse};
pub use app::App;
pub use ax1s_core::{Error, OrError, Result};
pub use ax1s_http_macros::{Input, any, delete, get, head, patch, post, put, route};
pub use axis::Axis;
pub use body::{Body, Stopped};
pub use chain::{Middleware, Next};
pub use connection::{Io, Stopping, Upgrade};
pub use context::RequestExt;
pub use cookie::{Cookie, Cookies, SameSite};
pub use extract::{
    Form, FromParts, FromRequest, Given, Input, Path, Peer, Query, Simple, Use, Valid, ViaParts,
    ViaRequest,
};
#[cfg(feature = "folder")]
pub use folder::Folder;
pub use handler::Handler;
pub use http::{
    HeaderMap, HeaderName, HeaderValue, Method, StatusCode as Status, Uri, header, request::Parts,
};
pub use json::Json;
pub use listener::Listener;
#[cfg(feature = "multipart")]
pub use multipart::{Multipart, Part};
pub use options::Options;
pub use routes::{Routed, Routes, any, delete, get, head, patch, post, put, route};
pub use shared::Needs;
pub use test::{Reply, TestApp, TestRequest};
#[cfg(feature = "tls")]
pub use tls::Tls;

/// What an app is made of. All of it can be left out, and what is misspelled does not compile.
///
/// | | | Without it |
/// | --- | --- | --- |
/// | `routes: [show, list]` | functions with `#[get(…)]` above them, or other [`Routes`] | |
/// | `groups: { "/admin": admin::routes() }` | routes under a path | |
/// | `share: [db, mailer]` | what routes can have as an argument, one of each type | |
/// | `wrap: [Log::new(), Cors::new()]` | what goes around everything, the outermost first | |
/// | `fallback: async \|\| "Nothing here"` | answers what no route does | 404 |
/// | `max_body: "5mb"` | the largest body it takes | 2 MB |
/// | `max_connections: 10_000` | more have to wait | 50,000 |
/// | `with: [shop::part()]` | the routes of other options and what they share, for an app in parts | |
/// | `tls: Tls::files("cert.pem", "key.pem")?` | speaks HTTPS, with the feature `tls` | HTTP |
/// | `drain: "30s"` | how long open requests may take when it stops | 30 s |
///
/// ```
/// use ax1s_http::{Axis, Status, get, options};
///
/// #[get("/")]
/// async fn home(greeting: Greeting) -> String { greeting.0 }
///
/// #[derive(Clone)]
/// struct Greeting(String);
///
/// let app = Axis::new(options! {
///     routes: [home, get("/health", async || "fine")],
///     share: [Greeting("Hello".into())],
///     fallback: async || (Status::NOT_FOUND, "Nothing here"),
/// });
/// # app.test();
/// ```
pub use ax1s_http_macros::options;

/// Some [`Routes`]: `routes![list, show]`.
pub use ax1s_http_macros::routes;

/// A request, with its body still to be read.
pub type Request = http::Request<Body>;

/// An answer.
pub type Response = http::Response<Body>;

/// For the macros only.
#[doc(hidden)]
pub mod __private {
    pub use crate::{
        answer::shape::{
            Empty, Maybe, MaybeReady, Ready, Shape, Tried, Values, WithStatus, with_status,
        },
        pick::{
            AnyInPath, Asked, ByInput, ByParts, ByRequest, ByShare, ByText, InPath, Pick,
            TextInPath,
        },
        routes::made,
    };
    pub use ax1s_validate as validate;
    pub use serde;
}

/// The examples of the README are tested too.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
pub struct Readme;
