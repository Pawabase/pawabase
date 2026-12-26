//! Changing rows: one statement, which gives the row back or changes nothing.
//!
//! The policy is asked about the row as it was and as it would be, defaults and triggers
//! included. A row its writer may not have ends the statement (`pb.deny`).
//!
//! - [`fields`]: which fields a body may set.
//! - [`returning`]: the row that comes back, and who the change was made by.
//! - [`create`], [`update`], [`delete`]: the three statements.

pub mod create;
pub mod delete;
pub mod fields;
pub mod returning;
pub mod update;
