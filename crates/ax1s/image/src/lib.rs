//! Pictures: open what people upload, change it, and write it small.
//!
//! ```
//! use ax1s_image::{Focus, Image};
//!
//! # let bytes = Image::blank(900, 600, "#ff8800".parse()?).jpeg(90)?;
//! let small = Image::open(&bytes)?.cover(400, 300, Focus::Smart).webp(80)?;
//! # ax1s_core::Result::<()>::Ok(())
//! ```
//!
//! What comes out never has more in it than the picture: where it was taken, and with what, is
//! gone. Photos stand upright, and their colors are right on every screen.
//!
//! [`Images`] does the same for many people at once, with a limit on memory, and with `ax1s-http`
//! a [`Change`] is read from the address: `/photos/cat?w=400&h=300&fit=cover&f=auto`.

mod change;
mod color;
mod effects;
mod fit;
mod images;
mod info;
mod look;
mod open;
mod over;
mod picture;
mod smart;
#[cfg(feature = "http")]
mod web;
mod write;

pub use ax1s_core::{Error, Result};
pub use change::Change;
pub use color::Color;
pub use fit::Focus;
pub use images::{Images, Made};
pub use info::Info;
pub use look::Fingerprint;
pub use open::Limits;
pub use picture::Image;
pub use write::Format;

/// The examples of the README are tested too.
#[cfg(all(doctest, feature = "http"))]
#[doc = include_str!("../README.md")]
pub struct Readme;
