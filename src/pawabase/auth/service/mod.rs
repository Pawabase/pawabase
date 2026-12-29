//! What all handlers share: the application, how a body is read, and limits.

mod body;
mod limits;
mod state;
mod text;

pub use body::sent;
pub use body::{Body, Paging, unprocessable};
pub use limits::{counted, network};
pub use state::{Auth, Svc};
pub use text::{like, title};
