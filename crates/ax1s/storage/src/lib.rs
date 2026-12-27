//! Files in S3 and everything like it, in a folder, or in memory. The same code for all of them.
//!
//! ```
//! use ax1s_storage::Storage;
//!
//! # tokio::runtime::Runtime::new()?.block_on(async {
//! let files = Storage::memory(); // or Storage::local("./files")?, or Storage::s3(…)?
//!
//! files.put("photos/cat.jpg", "a cat").await?;
//! let cat = files.get("photos/cat.jpg").await?;
//! let link = files.links("https://example.com/files", "at least 32 letters that nobody knows")?
//!     .link("photos/cat.jpg", "1h").await?;
//! # ax1s_core::Result::<()>::Ok(())
//! # })?;
//! # ax1s_core::Result::<()>::Ok(())
//! ```
//!
//! [`Storage`] is where to begin. A place of your own is a [`Backend`].

pub mod backend;
mod file;
mod get;
mod link;
mod links;
mod list;
mod local;
mod memory;
mod name;
mod put;
#[cfg(feature = "s3")]
mod s3;
mod storage;
mod upload;
#[cfg(feature = "http")]
mod web;
mod writer;

pub use ax1s_core::{ByteRange, Error, Result};
pub use backend::{Backend, How, Info, Page, Part, Unfinished};
pub use file::File;
pub use get::{Get, Open};
pub use link::Link;
pub use list::{List, Many};
pub use local::Local;
pub use put::{Data, Put};
#[cfg(feature = "s3")]
pub use s3::{Credentials, S3};
pub use storage::Storage;
pub use upload::{NewUpload, Upload};
#[cfg(feature = "http")]
pub use web::{Served, Want};
pub use writer::Writer;

/// The examples of the README are tested too.
#[cfg(all(doctest, feature = "http", feature = "s3"))]
#[doc = include_str!("../README.md")]
pub struct Readme;
