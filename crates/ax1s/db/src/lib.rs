//! Postgres, MySQL and SQLite behind one clean interface.
//!
//! Write SQL with your values in it. They are sent apart from the text, so they cannot change it.
//!
//! ```no_run
//! use ax1s_db::{Db, Result, Row, sql};
//!
//! #[derive(Row)]
//! struct User {
//!     id: i64,
//!     name: String,
//!     email: Option<String>,
//! }
//!
//! # async fn example() -> Result {
//! let db = Db::connect("postgres://localhost/shop").await?;
//!
//! let min = 18;
//! let users: Vec<User> = db.all(sql!("select * from users where age > {min}")).await?;
//! let count: i64 = db.value(sql!("select count(*) from users")).await?;
//! # Ok(()) }
//! ```
//!
//! The address chooses the database: `postgres://…`, `mysql://…`, `sqlite:shop.db` or
//! `sqlite::memory:`. Each is a feature of the same name; `postgres` is on by default.

// Without a database turned on, much of this has no one to use it.
#![cfg_attr(
    not(any(feature = "postgres", feature = "mysql", feature = "sqlite")),
    allow(dead_code, unreachable_code)
)]

// Lets the macros write `::ax1s_db` in this crate too.
extern crate self as ax1s_db;

mod db;
mod engine;
mod error;
mod executor;
mod insert;
mod lock;
#[cfg(feature = "mysql")]
mod mysql;
mod options;
#[cfg(feature = "postgres")]
pub mod postgres;
mod record;
mod rows;
mod sql;
#[cfg(feature = "sqlite")]
mod sqlite;
mod tx;
mod value;

pub use ax1s_core::{Error, Result};
pub use ax1s_db_macros::{Insert, Row, sql};
pub use db::Db;
pub use engine::Engine;
pub use error::Refused;
pub use executor::{Executor, Later};
pub use insert::Insert;
pub use lock::Lock;
pub use options::Options;
#[cfg(feature = "postgres")]
pub use postgres::Listener;
pub use record::{Column, Record, Row};
pub use rows::Rows;
pub use sql::{Bind, List, Sql, list};
pub use tx::Tx;
pub use value::{FromValue, Json, ToValue, Value};

/// The examples of the README are tested too.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
pub struct Readme;
