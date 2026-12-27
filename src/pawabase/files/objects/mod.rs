//! Files: what is known about one, and how that changes.
//!
//! A file has two halves. Its row in `files.objects` holds its name, owner, size and type; its
//! bytes are a blob in the [store](crate::files::store) under a name of our own. Rows change in
//! transactions, blobs are only ever added or let go, and that is why a file can be replaced
//! while someone else is still reading it.
//!
//! - [`model`]: a file's row.
//! - [`repository`]: finding, placing and removing rows.
//! - [`transfer`]: moving and copying.
//! - [`listing`]: the SQL behind lists and folders.
//! - [`names`]: what buckets and files may be called.
//! - [`sniff`]: what a file is, judged by its first bytes.

pub mod listing;
pub mod model;
pub mod names;
pub mod repository;
pub mod sniff;
pub mod transfer;
