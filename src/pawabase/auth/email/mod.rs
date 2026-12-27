//! What is done with a mail in between: confirming an address, a new password, links and codes to
//! sign in with.

mod change;
mod confirm;
mod recovery;

pub use change::changed;
pub use confirm::{by_link, code_on, magic_on, owner, verified};
pub use recovery::{can_recover, new_password};
