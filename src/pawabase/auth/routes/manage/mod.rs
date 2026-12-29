//! `/auth/v1/manage`: what Studio and the project's own servers do. Every change is written to the
//! audit log.

pub mod admins;
pub mod captcha;
pub mod devices;
pub mod domains;
pub mod history;
pub mod keys;
mod list;
pub mod machines;
pub mod orgs;
pub mod privacy;
pub mod profiles;
pub mod providers;
pub mod roles;
pub mod settings;
pub mod sso;
pub mod templates;
pub mod user_access;
mod user_change;
pub mod users;
