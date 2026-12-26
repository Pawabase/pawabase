//! Signing in with someone else's account.

mod arrive;
mod discovery;
mod finish;
mod identity;
mod options;
mod profile;
mod provider;
mod trip;

pub use arrive::{Back, arrive};
pub use discovery::Discovery;
pub use options::{KNOWN, Said, check};
pub use provider::{Provider, callback};
pub use trip::{Start, challenge_of, leave};
