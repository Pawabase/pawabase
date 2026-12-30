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
//! Other parts of the server never call this one. They send through `crate::engine::post`, which
//! [`install`] takes over, so sign-in mail uses the same provider and appears in the same log.

// this folder is a crate of its own; inside it, `crate::mail` still means here
use crate as mail;
use pawabase_engine as engine;

mod insights;
mod jobs;
mod messages;
mod provider;
mod routes;
mod state;
mod templates;
#[cfg(test)]
mod tests;

use ax1s_http::{Options, options};
use std::sync::Arc;

use crate::engine::{App, post::Post};
use arc_swap::ArcSwap;

use crate::mail::{provider::Provider, state::Mail};

/// The part's own tables, in the schema `mail`.
pub const MIGRATIONS: crate::engine::db::Migrations =
    &[("mail/0001_mail", include_str!("migrations/0001_mail.sql"))];

/// 10 MB of attachments, written as base64, and the text around them.
const MOST_BODY: usize = 16 << 20;

/// Starts the mail part and gives back its addresses.
///
/// Takes over sending for the whole server, handles queued mail, and starts the upkeep task. Fails
/// when the saved provider cannot be read, which means the server's secret changed.
pub async fn install(app: &Arc<App>) -> anyhow::Result<Options> {
    let provider = Provider::load(app)
        .await
        .map_err(|error| anyhow::anyhow!("the mail provider: {}", error.message))?;
    let mail =
        Arc::new(Mail { app: Arc::downgrade(app), provider: ArcSwap::from_pointee(provider) });
    app.share(Arc::new(Post(mail.clone())));
    app.people.add(messages::Sent);
    app.jobs.handle("mail", jobs::Queued(mail.clone()));
    app.every("1h", "old messages", |app| async move { jobs::forget_old(&app).await });
    tokio::spawn(jobs::look_after(mail.clone(), app.news.subscribe()));
    Ok(options! { routes: [routes::router().max_body(MOST_BODY)], share: [mail] })
}
