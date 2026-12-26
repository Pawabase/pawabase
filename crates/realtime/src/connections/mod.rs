//! One listener, a WebSocket or an event stream, from its first frame to its last.
//!
//! - [`identity`]: who is on a connection, and until when.
//! - [`connection`]: the connection itself, and the queue of what it is sent.
//! - [`close_codes`]: the numbers a client sees when it is closed.
//! - [`rate`]: how fast one connection may send.
//! - [`socket`]: reading and writing a WebSocket until either side ends it.
//! - [`session`]: takes each frame of a client, and answers it.
//! - [`frames`]: what each kind of frame does.

pub mod close_codes;
pub mod connection;
pub mod frames;
pub mod identity;
pub mod rate;
pub mod session;
pub mod socket;
