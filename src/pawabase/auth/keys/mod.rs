//! Keys that stand for a caller, and the machines that have some.
//!
//! A person's own key (`pbu_…`) lets a script act as them. A machine is a caller that is not a
//! person: a service or an AI agent, with roles and keys (`pbm_…`) of its own. Both kinds are
//! asked for by an admin or a person, shown once, and kept only as a hash.
//!
//! - `key` makes, lists and takes back keys.
//! - `scopes` says what is left of someone's permissions in a key that is limited.
//! - `machine` is the machines themselves.
//! - `token` trades a machine's key for a token.
//! - `resolve` answers whose key a request came with.

mod key;
mod machine;
mod resolve;
mod scopes;
mod token;

pub use key::{KEY_SESSION, Limits, New, Owner, list, revoke};
pub use machine::{Change, MACHINE_SESSION, Machine, machine, machines};
pub use resolve::{Known, Resolver};
pub use token::{LONGEST_TOKEN, client_credentials};
