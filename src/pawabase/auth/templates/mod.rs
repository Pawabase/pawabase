//! What the emails say: ours, until an admin writes their own.

mod fill;
mod ours;
mod store;

pub use fill::{Template, escape};
pub use ours::names;
pub use store::{forget, load, save, view};
