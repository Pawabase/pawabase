//! How mail leaves the server.

mod config;
mod deliver;
mod model;
mod parcel;
mod sendly;
mod smtp;

pub use config::{Provider, Source, Way, word};
pub use model::{Block, MASK, Try};
pub use parcel::{File, Parcel};
pub use sendly::Sendly;
pub use smtp::{server, why};
