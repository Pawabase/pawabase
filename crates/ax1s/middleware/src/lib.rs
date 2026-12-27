//! What every web app needs around its routes: CORS, compression, limits, timeouts, request ids,
//! security headers and logging, for `ax1s-http`.
//!
//! ```
//! use ax1s_http::{Axis, get, options};
//! use ax1s_middleware::{Compress, Cors, Limit, Log, RequestId, Secure, Timeout};
//!
//! let app = Axis::new(options! {
//!     routes: [get("/", async || "hello")],
//!     wrap: [
//!         RequestId::new(),
//!         Log::new(),
//!         Cors::new().origin("https://example.com").credentials(),
//!         Compress::new(),
//!         Secure::new(),
//!         Timeout::new("10s"),
//!         Limit::per_minute(100),
//!     ],
//! });
//! ```
//!
//! The first one is the outermost: it sees the request first and the answer last. This order is a
//! good one. `Cors` stands before what may refuse a request, so that a browser can read why.

mod address;
mod auth;
mod compress;
mod cors;
mod counter;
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
pub use counter::Counter;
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
