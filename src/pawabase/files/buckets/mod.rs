//! Buckets: what they are, who may do what in them, and the copy of them held in memory.
//!
//! - [`model`]: a bucket as it is stored, and what it accepts.
//! - [`pictures`]: which changed pictures a bucket hands out.
//! - [`access`]: decides whether a caller may do something, in memory or as SQL.
//! - [`cache`]: every bucket in memory, read again when it may be old.
//! - [`draft`]: a bucket being made or changed, checked and saved.

pub mod access;
pub mod cache;
pub mod draft;
pub mod model;
pub mod pictures;
