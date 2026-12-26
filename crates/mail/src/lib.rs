//! `/mail/v1`: the project's email. Its provider, what was sent and what became of it, and
//! templates.
//!
//! - `routes` holds the addresses, one file for each thing they are about.
//! - `messages` takes a message from a request to the provider, and writes down every step.
//! - `provider` knows how to send: a mail server, or Sendly.
//! - `templates` fills in what is written in Studio.
//! - `insights` counts what arrived and what did not.
//! - `jobs` works through the queue and lets go of old messages.
//!
//! Other parts of the server never call this one. They send through `kernel::post`, which
//! [`install`] takes over, so sign-in mail uses the same provider and appears in the same log.

mod insights;
mod jobs;
mod messages;
mod provider;
mod routes;
mod state;
mod templates;
#[cfg(test)]
mod tests;

use std::sync::Arc;

use arc_swap::ArcSwap;
use axum::{Extension, Router, extract::DefaultBodyLimit};
use kernel::{App, post::Post};

use crate::{provider::Provider, state::Mail};

/// The part's own tables, in the schema `mail`.
pub const MIGRATIONS: kernel::db::Migrations = &[(
    "mail/0001_mail",
    include_str!("../migrations/0001_mail.sql"),
)];

/// 10 MB of attachments, written as base64, and the text around them.
const MOST_BODY: usize = 16 << 20;

/// Starts the mail part and gives back its addresses.
///
/// Takes over sending for the whole server, handles queued mail, and starts the upkeep task. Fails
/// when the saved provider cannot be read, which means the server's secret changed.
pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    let provider = Provider::load(app)
        .await
        .map_err(|error| anyhow::anyhow!("the mail provider: {}", error.message))?;
    let mail = Arc::new(Mail {
        app: Arc::downgrade(app),
        provider: ArcSwap::from_pointee(provider),
    });
    app.share(Arc::new(Post(mail.clone())));
    app.jobs.handle("mail", jobs::Queued(mail.clone()));
    tokio::spawn(jobs::look_after(mail.clone(), app.news.subscribe()));
    Ok(routes::router()
        .layer(DefaultBodyLimit::max(MOST_BODY))
        .layer(Extension(mail)))
}
