//! How people may sign in to this project: what an admin chose in `/auth/v1/manage/settings`.

mod check;
mod defaults;
mod redirects;
mod settings;
mod store;

pub use settings::{OrgPermission, OrgRole, Orgs, PasswordPolicy, Settings, TokenClaims};
pub use store::{Config, providers};
