//! Changes to tables, on the channel `resource:<table>`: heard by whoever the table's own
//! policies let read the row.
//!
//! - [`visible`]: which tables are told about, and what of a row is shown.
//! - [`tell`]: one event, to those who may see it.
//! - [`replay`]: the last changes, for whoever asks later.

pub mod replay;
pub mod tell;
pub mod visible;
