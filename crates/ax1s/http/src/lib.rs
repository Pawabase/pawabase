//! A small, fast HTTP server. Say what you need as arguments, and return what you have.
//!
//! ```no_run
//! use ax1s_http::{App, Path, Result};
//!
//! #[tokio::main]
//! async fn main() -> Result {
//!     App::new()
//!         .get("/", async || "Hello")
//!         .get("/hello/{name}", async |Path(name): Path<String>| format!("Hello, {name}"))
//!         .listen("127.0.0.1:3000")
//!         .await
//! }
//! ```
//!
//! [`Request`] and [`Response`] are those of the `http` crate, so everything else in Rust that
//! speaks `http` fits.

mod answer;
mod app;
mod body;
mod chain;
mod context;
mod extract;
mod handler;
mod json;
mod router;
mod routes;
mod serve;
mod shared;
mod test;

pub use answer::{Event, Html, IntoEvent, IntoResponse, Redirect, Sse};
pub use app::App;
pub use ax1s_core::{Error, OrError, Result};
pub use body::Body;
pub use chain::{Middleware, Next};
pub use context::RequestExt;
#[cfg(feature = "validate")]
pub use extract::Valid;
pub use extract::{
    Form, FromParts, FromRequest, Given, Path, Peer, Query, Use, ViaParts, ViaRequest,
};
pub use handler::Handler;
pub use http::{
    HeaderMap, HeaderName, HeaderValue, Method, StatusCode as Status, Uri, header, request::Parts,
};
pub use json::Json;
pub use routes::Routes;
pub use shared::Needs;
pub use test::{Reply, TestApp, TestRequest};

/// A request, with its body still to be read.
pub type Request = http::Request<Body>;

/// An answer.
pub type Response = http::Response<Body>;

/// The examples of the README are tested too.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
pub struct Readme;
