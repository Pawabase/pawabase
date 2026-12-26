//! Reading rows: what is asked and what the policy allows, in one query that gives back JSON.
//!
//! - [`address`]: what an address asks for.
//! - [`filter`]: one filter as SQL.
//! - [`search`]: looking for words.
//! - [`builder`]: who is asking and about what, while a query is put together.
//! - [`list`]: a page of rows.
//! - [`cursor`]: going on where the last page ended.
//! - [`one`]: one row by its key.

pub mod address;
pub mod builder;
pub mod cursor;
pub mod filter;
pub mod list;
pub mod one;
pub mod search;
