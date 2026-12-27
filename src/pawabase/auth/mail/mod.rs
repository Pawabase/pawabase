//! Our own emails: asking for one, and writing it.

mod letter;
mod queue;
mod write;

pub use queue::{must_confirm, not_too_many, on_its_way};
