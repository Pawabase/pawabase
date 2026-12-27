//! Changes to the database, built into your program and run in order.
//!
//! One file for each change, in a folder beside your `Cargo.toml`:
//!
//! ```text
//! migrations/
//!   0001_users.sql
//!   0002_orders.sql
//!   0003_index.postgres.sql     only for Postgres
//!   0003_index.sql              for every other database
//! ```
//!
//! ```sql
//! create table users (id bigint primary key, name varchar(100) not null);
//!
//! -- down
//! drop table users;
//! ```
//!
//! ```no_run
//! use ax1s_migrate::migrations;
//!
//! # async fn example(db: ax1s_db::Db) -> ax1s_core::Result {
//! # /*
//! migrations!("migrations").up(&db).await?;
//! # */
//! # migrations!("examples/migrations").up(&db).await?;
//! # Ok(())
//! # }
//! ```
//!
//! - Several servers can start at once: one runs the files, the others wait.
//! - In Postgres and SQLite each file runs in a transaction, so a failure leaves nothing half
//!   done. MySQL saves every change to a table at once; see [`Migrations::up`].
//! - A file that was changed after it ran is refused, with its name.

mod error;
mod lex;
mod migrations;
mod name;
mod plan;
mod run;
mod split;
#[cfg(test)]
mod split_tests;
mod status;
mod table;

pub use migrations::Migrations;
pub use run::{Change, Direction};
pub use status::{State, Status};

/// Builds the files of a folder into your program, and gives [`Migrations`].
///
/// The folder is relative to the `Cargo.toml` of the crate that calls this. A name that is not
/// right, and two files with one number, are errors when you compile.
///
/// Changing a file builds your crate again. Cargo cannot see by itself that a **new** file was
/// added; tell it with a `build.rs`:
///
/// ```no_run
/// println!("cargo::rerun-if-changed=migrations");
/// ```
///
/// Without that, a file in the folder that was not built in is a warning in the log.
pub use ax1s_migrate_macros::migrations;

/// Runs the examples of the README.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
struct Readme;
