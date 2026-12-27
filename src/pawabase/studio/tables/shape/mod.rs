//! What a table is, as Studio describes it, and what has to be done to the database for it to be so.
//!
//! Nothing in this folder touches the database. `define` reads a definition from the catalog, `complete` checks one that was sent, and `create` and `plan`
//! turn the difference between two of them into [`Change`]s: SQL that does it, and SQL that undoes it.

mod change;
mod complete;
mod create;
mod define;
mod indexes;
mod links;
mod plan;
mod rules;
mod settings;
mod types;

pub use change::Change;
pub use complete::{complete, fields};
pub use create::create;
pub use define::define;
pub use indexes::declared;
pub use plan::plan;
pub use settings::settings;
pub use types::{check_name, table_name};
