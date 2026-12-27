//! The SQL behind `/control/v1`.
//!
//! Functions here take a connection and give back rows as the API shows them. They decide nothing
//! about who may ask: that is done before, in [`crate::control::routes`].

pub mod audit;
pub mod events;
pub mod keys;
pub mod overview;
pub mod requests;
pub mod usage;
