//! Email templates: filling them in, checking and keeping them.

mod model;
mod render;
mod store;

pub use model::{Body, Kit, Preview, Publish, Rename, name};
pub use render::{fill, filled};
pub use store::{KIT, ROW, find, gone, note, old};
