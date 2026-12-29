//! Messages: from a request, through the queue, to the provider.

mod compose;
mod deliver;
mod model;
mod person;
mod store;

pub use compose::compose;
pub use deliver::{at_once, queue};
pub use model::{Body, Message};
pub use person::Sent;
pub use store::{ROW, gone, write_down};
