//! Who is on which channel, who is present, and handing a message to all of them.
//!
//! Frames are put in queues while the channel is held, which never waits, so joins, leaves and
//! messages arrive in the order they happened.
//!
//! - [`registry`]: the maps themselves, and counting what they hold.
//! - [`admission`]: letting connections in, and taking them out of everything.
//! - [`membership`]: joining and leaving channels.
//! - [`presence`]: who shows themselves on a channel.
//! - [`delivery`]: a message to everyone on a channel.
//! - [`activity`]: what was told lately, for Studio.

pub mod activity;
pub mod admission;
pub mod delivery;
pub mod membership;
pub mod presence;
pub mod registry;
