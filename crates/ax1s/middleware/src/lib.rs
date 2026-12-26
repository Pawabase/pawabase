//! What every web app needs around its routes: CORS, compression, limits, timeouts, request ids,
//! security headers and logging, for `ax1s-http`.
//!
//! ```
//! use ax1s_http::App;
//! use ax1s_middleware::{Compress, Cors, Limit, Log, RequestId, Secure, Timeout};
//!
//! let app = App::new()
//!     .wrap(RequestId::new())
//!     .wrap(Log::new())
//!     .wrap(Cors::new().origin("https://example.com").credentials())
//!     .wrap(Compress::new())
//!     .wrap(Secure::new())
//!     .wrap(Timeout::new("10s"))
//!     .wrap(Limit::per_minute(100))
//!     .get("/", async || "hello");
//! ```
//!
//! The first one is the outermost: it sees the request first and the answer last. This order is a
//! good one. `Cors` stands before what may refuse a request, so that a browser can read why.

mod address;
mod auth;
mod compress;
mod cors;
mod limit;
mod log;
mod request_id;
mod secure;
mod timeout;
mod vary;

pub use address::client_ip;
pub use auth::{Basic, Bearer};
pub use compress::Compress;
pub use cors::Cors;
pub use limit::Limit;
#[cfg(feature = "redis")]
pub use limit::RedisServer;
pub use log::Log;
pub use request_id::{ReqId, RequestId};
pub use secure::Secure;
pub use timeout::Timeout;

/// The code in the README must work too.
#[cfg(all(doctest, feature = "redis"))]
#[doc = include_str!("../README.md")]
struct Readme;
