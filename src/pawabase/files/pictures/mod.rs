//! Pictures in another size, shape or format, made when first asked for and kept for the next
//! time.
//!
//! A small file can hold a huge picture, so what is opened, what is made and how many at once
//! are all bounded.
//!
//! - [`transform`]: reads what was asked, and works out the size of the result.
//! - [`render`]: opens a picture, changes it and writes it. It knows nothing of requests.
//! - [`serve`]: the answer to a request, with the bucket's limits applied.
//! - [`cache`]: results kept on disk.

pub mod cache;
pub mod render;
pub mod serve;
pub mod transform;

use std::sync::Arc;

/// The largest file that is opened.
pub(crate) const MOST_BYTES: i64 = 25 << 20;

/// The most pixels it may hold once opened.
pub(crate) const MOST_PIXELS: u64 = 40_000_000;

/// The most memory opening one may take.
pub(crate) const MOST_MEMORY: u64 = 200 << 20;

/// The longest side of any result.
pub(crate) const LONGEST_SIDE: u32 = 4096;

/// AVIF takes so long to write that only pictures up to this size are.
pub(crate) const MOST_AVIF: u64 = 4_000_000;

/// All kept results together, in bytes.
pub(crate) const MOST_KEPT: u64 = 512 << 20;

/// How many pictures are made at once: each may hold two hundred megabytes for a moment.
pub fn render_slots() -> Arc<tokio::sync::Semaphore> {
    Arc::new(tokio::sync::Semaphore::new(
        std::thread::available_parallelism().map_or(1, |n| (n.get() / 2).clamp(1, 2)),
    ))
}
