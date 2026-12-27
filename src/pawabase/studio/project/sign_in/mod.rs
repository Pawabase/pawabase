//! How people sign in, in the words of Studio's page.
//!
//! The page and the sign-in part name the same settings differently, and the page has some this server does nothing with. `read` puts the server's in the
//! page's words, `change` puts a change back, and `unsupported` refuses a choice that would do nothing, so that nothing on the page is only for show.

mod change;
mod emails;
mod providers;
mod read;
mod unsupported;

pub use change::change_auth;
pub use read::auth;

/// What stands for a secret that is there. The page sends it back when the secret was not touched.
pub const HELD: &str = "••••••••";
