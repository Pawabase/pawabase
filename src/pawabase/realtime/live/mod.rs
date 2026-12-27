//! Live queries: a list from `/rest/v1`, read again when its table changes and sent when the
//! answer is another one.
//!
//! The reading is a request to our own address as whoever asked, so what comes back is exactly
//! what they could have read. People who ask the same thing as the same person share one
//! reading.
//!
//! - [`query`]: what a live query reads.
//! - [`group`]: everyone who asked the same thing as the same person.
//! - [`registry`]: all groups, and waking those whose table changed.
//! - [`open`]: opening and closing a live query.
//! - [`follow`]: reading again after each change.
//! - [`evaluate`]: one reading.

pub mod evaluate;
pub mod follow;
pub mod group;
pub mod open;
pub mod query;
pub mod registry;
