//! What the project keeps about one person: handing all of it over, and forgetting it.
//!
//! What the other parts keep (requests, mails, calls) comes from `engine::people`. Rows in the
//! project's own tables and files are the app's, and are not touched.

mod copy;
mod erase;
mod requests;

pub use copy::copy;
pub use erase::erase;
pub use requests::{Request, list};
