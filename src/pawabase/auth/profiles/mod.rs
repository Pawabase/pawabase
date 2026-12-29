//! Token profiles: short tokens for other services, with exactly the facts each one needs.
//!
//! They are signed with the project's own keys, so a service checks them with the same JWKS. Their
//! audience is never ours, so none of them opens this project.

mod facts;
mod profile;

pub use facts::{claims, facts};
pub use profile::TokenProfile;
