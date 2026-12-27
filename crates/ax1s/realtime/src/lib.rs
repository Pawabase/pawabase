//! WebSockets as routes. What a page sends comes in, and what you send goes out:
//!
//! ```
//! # #[cfg(feature = "http")] {
//! use ax1s_http::{Axis, options};
//! use ax1s_realtime::{Result, Socket, ws};
//!
//! #[ws("/echo")]
//! async fn echo(mut socket: Socket) -> Result {
//!     while let Some(frame) = socket.next().await {
//!         socket.send(frame).await?;
//!     }
//!     Ok(())
//! }
//!
//! let app = Axis::new(options! { routes: [echo] });
//! # app.test();
//! # }
//! ```
//!
//! On top of that there are topics, when you want them. A [`Live`] carries what is published to
//! everyone who subscribed, on one server or on many, lets them catch up after a break, and knows
//! who is there:
//!
//! ```
//! # #[cfg(feature = "http")] {
//! use ax1s_http::{Axis, options};
//! use ax1s_realtime::{Live, Result, Socket, ws};
//!
//! #[ws("/chat/{room}")]
//! async fn chat(mut socket: Socket, room: String, live: Live) -> Result {
//!     socket.subscribe(&live, &room).await?;
//!     while let Some(text) = socket.read::<String>().await? {
//!         live.publish(&room, &text).await?;
//!     }
//!     Ok(())
//! }
//!
//! let app = Axis::new(options! { routes: [chat], share: [Live::memory()] });
//! # app.test();
//! # }
//! ```

mod live;
mod members;
mod message;
#[cfg(feature = "redis")]
mod redis;
mod subscription;
mod topic;
#[cfg(feature = "http")]
mod web;

pub use ax1s_core::{Error, Result};
#[cfg(feature = "http")]
/// A route that is a WebSocket. It takes `mut socket: Socket`, and any argument a route with
/// `#[get(…)]` can have. Those are read first: when one is wrong, the answer is an error, and no
/// socket is opened. It returns nothing or a `Result`.
///
/// - `max_message = "1mb"`: the largest frame it takes. 256 KB, unless you say otherwise.
/// - `origins = ["https://app.example.com"]`: pages of these sites may connect too, or `["*"]`.
///   Without it only pages of the same address may, since a browser sends cookies along.
pub use ax1s_http_macros::ws;
pub use live::{Live, Publish};
pub use members::{Member, Presence};
pub use message::{Kind, Message, Place};
pub use subscription::{Subscription, Update};
#[cfg(feature = "http")]
pub use web::{Action, Ask, CLIENT, Frame, Opening, Socket, Verdict, everyone};

/// Stands in front of a topic's name for the news about its members. People cannot write it.
const MEMBERS: char = '\u{1}';

fn members_key(channel: &str) -> String {
    format!("{MEMBERS}{channel}")
}

/// Names come from browsers too, so they are short and plain.
fn check_topic(name: &str) -> Result {
    let plain = |letter: char| !letter.is_control() && !matches!(letter, '{' | '}');
    if name.is_empty() || name.len() > 200 || !name.chars().all(plain) {
        return Err(Error::invalid(
            "The name of a topic has 1 to 200 letters, without braces or control characters.",
        )
        .code("invalid_topic"));
    }
    Ok(())
}

fn check_name(name: &str) -> Result {
    if name.is_empty() || name.len() > 200 || name.chars().any(char::is_control) {
        return Err(Error::invalid("A name has 1 to 200 letters, without control characters.")
            .code("invalid_name"));
    }
    Ok(())
}

/// For the macro only.
#[cfg(feature = "http")]
#[doc(hidden)]
pub mod __private {
    pub use crate::web::{Ending, Opening};
}

/// The examples of the README are tested too.
#[cfg(all(doctest, feature = "http"))]
#[doc = include_str!("../README.md")]
pub struct Readme;
