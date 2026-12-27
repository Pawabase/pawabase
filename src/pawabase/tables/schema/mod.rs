//! The shape of tables: what may be changed about it, and how it is changed safely.
//!
//! - [`names`]: which names tables, fields and indexes can have, and finding a table.
//! - [`alter`]: running changes to a table's shape, all or none.
//! - [`types`]: the types a field can have, and its default.
//! - [`columns`]: a field as SQL.
//! - [`settings`]: a table's settings, and what the database does because of them.
//! - [`rename`]: the settings after a field got another name, or went.

pub mod alter;
pub mod columns;
pub mod names;
pub mod rename;
pub mod settings;
pub mod types;
