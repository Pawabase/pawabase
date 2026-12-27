//! DNS lookups and a DNS server, written from scratch.
//!
//! ```no_run
//! # async fn example(token: String) -> ax1s_dns::Result {
//! use ax1s_dns::Dns;
//!
//! let dns = Dns::system()?; // or Dns::new(["1.1.1.1", "8.8.8.8"])
//! let addresses = dns.ip("example.com").await?;
//! let mail = dns.mx("example.com").await?; // the first choice first
//! let theirs = dns.has_txt("_verify.example.com", &token).await?;
//! # Ok(()) }
//! ```
//!
//! And a server of your own:
//!
//! ```no_run
//! # async fn example() -> ax1s_dns::Result {
//! use ax1s_dns::{Server, Zone};
//!
//! let zone = Zone::new("example.com")
//!     .ttl("5m")
//!     .a("@", [203, 0, 113, 10])
//!     .cname("www", "example.com")
//!     .a("*", [203, 0, 113, 11]);
//!
//! Server::new().zone(zone).listen("0.0.0.0:53").await?;
//! # Ok(()) }
//! ```
//!
//! **Names** are plain text everywhere: lower case, without a dot at the end (`"example.com"`).
//! The root is `"."`. A dot, a backslash or a strange byte inside a label is written `\.`, `\\` or
//! `\000`. What you pass in may have capitals and a dot at the end.

mod client;
mod kind;
mod name;
mod record;
mod server;
mod wire;
mod zone;

pub use ax1s_core::{Error, Result};
pub use client::{Dns, IntoServer};
pub use kind::Kind;
pub use name::reverse_name;
pub use record::{Caa, Data, Mx, Record, Soa, Srv};
pub use server::{Answer, Bound, IntoAnswer, Question, Server, Stop};
pub use zone::Zone;

/// Makes sure that the code in the README works.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
struct Readme;
