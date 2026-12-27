//! Sending a file: all of it, a part, or word that the copy someone has is still right.
//!
//! Files come from people. Whatever one of them is, a browser must not run it on this address,
//! where it could act as whoever opens it. [`headers`] sees to that for every file sent.

pub mod conditions;
pub mod headers;
pub mod serve;
