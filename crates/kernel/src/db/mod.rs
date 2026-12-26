//! The database: connections to it, and the changes each part makes to it.
//!
//! - `connect` says how to reach it, and keeps two pools: one for us, and one that can touch
//!   nothing of ours, for SQL someone wrote.
//! - `migrate` changes the database, once and in order, before anything else runs.

mod connect;
mod migrate;

pub use connect::{SQL_ROLE, config, open_sql, pool, sql_pool, tidy, tls};
pub use migrate::{MIGRATIONS, Migrations, migrate};
