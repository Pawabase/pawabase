//! Links that do one thing with one file for a while: read it, or put it there. Whoever has one
//! needs no key.
//!
//! What a link allows is in the link, signed and for anyone to read, so nobody's address is in
//! it. The signature also covers the method, the bucket and the name, which are not in it: they
//! are taken from the request, so a link used for anything else is simply not signed.

pub mod grant;
pub mod upload;

use crate::engine::Error;

/// A link works for 7 days at most.
pub(crate) const LONGEST_SECONDS: i64 = 7 * 86_400;

/// A link to the store itself cannot be called back, so it is short.
pub(crate) const LONGEST_DIRECT_SECONDS: i64 = 3600;

/// The method a link for reading is signed for.
pub(crate) const READ: &str = "GET";

/// The method a link for sending is signed for.
pub(crate) const WRITE: &str = "PUT";

/// The method a link for finishing a direct upload is signed for.
pub(crate) const COMPLETE: &str = "POST";

/// The answer when a direct link is asked of a project that keeps its files itself.
pub(crate) fn no_direct() -> Error {
    Error::invalid(
        "This project keeps its files itself: there is no store to link \
         to directly. Leave out \"direct\".",
    )
    .code("no_direct_links")
}
