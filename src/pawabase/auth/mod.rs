//! `/auth/v1`: people, how they sign in and what they are allowed, and who may use Studio.
//!
//! - `routes` holds the addresses, one file for each thing they are about.
//! - `users`, `passwords`, `codes` and `sessions` are what every way to sign in is built from.
//! - `email`, `oauth`, `mfa` and `passkeys` are the ways themselves.
//! - `orgs` decides what a member may do in an organization.
//! - `admins` is about Studio, whose people are kept apart from the project's.
//! - `config` holds what an admin chose, `hooks` asks the project's own functions, and `history`
//!   writes down what happened.
//! - `mail` and `templates` write our emails; `jobs` sends them, and lets go of what is over.
//! - `service` is what all handlers share, and `pages` the few pages a browser sees.
//!
//! A way to sign in ends in `Svc::sign_in`. Nothing else makes a session, so the second step,
//! limits and history are the same for all of them.

mod admins;
mod codes;
mod config;
mod email;
mod history;
mod hooks;
mod jobs;
mod mail;
mod mfa;
mod oauth;
mod orgs;
mod pages;
mod passkeys;
mod passwords;
mod routes;
mod service;
mod sessions;
mod templates;
mod users;

use ax1s_http::{Options, options};
use std::sync::Arc;

use crate::engine::App;

pub use config::Orgs;
pub use hooks::{Hooks, set_hooks};
pub use orgs::{Role, catalog, check_permissions, project_roles, role_key, roles_of};
pub use service::counted;

/// The part's own tables, in the schema `auth`.
pub const MIGRATIONS: crate::engine::db::Migrations = &[
    ("auth/0001_auth", include_str!("migrations/0001_auth.sql")),
    ("auth/0002_studio", include_str!("migrations/0002_studio.sql")),
    ("auth/0003_active", include_str!("migrations/0003_active.sql")),
];

/// What is sent here is small.
const MOST_BODY: usize = 256 << 10;

/// Starts the sign-in part and gives back its addresses.
///
/// Sends its mails through the job queue, sees to it that a project without admins can get its
/// first, and cleans up every hour. Fails when the password threads cannot start, or when the first
/// admin's settings cannot be used.
pub async fn install(app: &Arc<App>) -> anyhow::Result<Options> {
    let auth = Arc::new(service::Auth::new(&app.settings));
    jobs::send_letters(app, &auth);
    let svc = service::Svc { app: app.clone(), auth: auth.clone() };
    admins::first(&svc).await?;
    app.every("1h", "ended sign-ins", |app| async move { jobs::sweep(&app).await });
    Ok(options! { routes: [routes::router().max_body(MOST_BODY)], share: [svc] })
}
