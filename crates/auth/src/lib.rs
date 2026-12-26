//! `/auth/v1`: people, how they sign in and what they are allowed, and who may use Studio.

mod admins;
mod codes;
mod config;
mod email;
mod history;
mod hooks;
mod links;
mod mail;
mod manage;
mod mfa;
mod oauth;
mod oidc;
mod orgs;
mod org_access;
mod passkeys;
mod passwords;
mod service;
mod sessions;
mod signin;
mod sweep;
mod templates;
mod users;

use std::sync::Arc;
use axum::{Extension, Router, extract::DefaultBodyLimit};
use kernel::App;

pub use config::Orgs;
pub use hooks::{Hooks, set_hooks};
pub use org_access::{Role, catalog, check_permissions, project_roles, role_key, roles_of};
pub use service::counted;

pub const MIGRATIONS: kernel::db::Migrations = &[("auth/0001_auth", include_str!("../migrations/0001_auth.sql")), ("auth/0002_studio", include_str!("../migrations/0002_studio.sql"))];
/// What is sent here is small.
const MOST_BODY: usize = 256 << 10;

pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    let auth = Arc::new(service::Auth::new(&app.settings)?);
    mail::handle(app, &auth);
    let svc = service::Svc { app: app.clone(), auth: auth.clone() };
    admins::first(&svc).await?;
    sweep::start(app);
    Ok(Router::new()
        .merge(signin::routes()).merge(email::routes()).merge(links::routes()).merge(oauth::routes()).merge(mfa::routes()).merge(passkeys::routes())
        .merge(orgs::routes()).merge(admins::routes()).merge(manage::routes())
        .layer(DefaultBodyLimit::max(MOST_BODY)).layer(Extension(auth)))
}
