//! A file on its way in. It is written beside the others first, and has its name only once all
//! of it is safe.
//!
//! Its blob is written down as loose before a byte is stored. Whatever then goes wrong (a
//! refusal, someone who leaves, a crash), the [sweeper](crate::files::jobs::sweep) finds it there.
//!
//! - [`rules`]: what an upload is allowed to become.
//! - [`arriving`]: the blob while it has no name yet.
//! - [`receive`]: the steps from the request to the finished file.

pub mod arriving;
pub mod receive;
pub mod rules;
