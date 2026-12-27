//! `/auth/v1/manage`: what Studio and the project's own servers do. Every change is written to the
//! audit log.

pub mod admins;
pub mod history;
mod list;
pub mod orgs;
pub mod providers;
pub mod roles;
pub mod settings;
pub mod templates;
pub mod user_access;
mod user_change;
pub mod users;
