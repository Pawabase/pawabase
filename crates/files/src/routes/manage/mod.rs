//! What Studio and secret keys manage: buckets, the files in them, and how much they hold.
//!
//! Every handler below takes [`kernel::Admin`], so a publishable key or a signed-in person never
//! gets this far.

pub mod buckets;
pub mod objects;
pub mod stats;

/// The page and its size, within bounds: 50 on a page unless asked otherwise, 200 at most.
pub(crate) fn page_bounds(page: Option<i64>, per_page: Option<i64>) -> (i64, i64) {
    (
        page.unwrap_or(1).clamp(1, 1_000_000),
        per_page.unwrap_or(50).clamp(1, 200),
    )
}
