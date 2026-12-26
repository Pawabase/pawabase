//! `/mail/v1`: email of the project. Its provider, what was sent and what became of it, and templates.

mod insights;
mod provider;
mod send;
mod sendly;
mod templates;
#[cfg(test)] mod tests;

use std::{sync::{Arc, Weak}, time::Duration};
use arc_swap::ArcSwap;
use axum::{Extension, Router, extract::DefaultBodyLimit, routing::{delete, get, post}};
use kernel::{App, post::Post};
use tokio::sync::broadcast::error::RecvError;
use provider::Provider;

pub const MIGRATIONS: kernel::db::Migrations = &[("mail/0001_mail", include_str!("../migrations/0001_mail.sql"))];
/// 10 MB of attachments, written as text.
const MOST_BODY: usize = 16 << 20;
/// How long what was sent is kept.
const KEPT_DAYS: i32 = 90;

pub struct Mail { app: Weak<App>, provider: ArcSwap<Provider> }
type M = Extension<Arc<Mail>>;

pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    let mail = Arc::new(Mail { app: Arc::downgrade(app), provider: ArcSwap::from_pointee(Provider::load(app).await.map_err(|e| anyhow::anyhow!("the mail provider: {}", e.message))?) });
    app.share(Arc::new(Post(mail.clone())));
    app.jobs.handle("mail", send::Queued(mail.clone()));
    tokio::spawn(look_after(mail.clone(), app.news.subscribe()));
    Ok(Router::new()
        .route("/mail/v1/send", post(send::send)).route("/mail/v1/hooks/sendly", post(sendly::hook)).route("/mail/v1/hooks/sendly/own", post(sendly::hook))
        .route("/mail/v1/manage/mail/config", get(provider::config)).route("/mail/v1/manage/mail/connection", post(provider::connection)).route("/mail/v1/manage/mail/provider", get(provider::show).put(provider::save).delete(provider::remove))
        .route("/mail/v1/manage/mail/log", get(send::list)).route("/mail/v1/manage/mail/log/{id}", get(send::one)).route("/mail/v1/manage/mail/log/{id}/retry", post(send::again)).route("/mail/v1/manage/mail/log/{id}/cancel", post(send::cancel))
        .route("/mail/v1/manage/mail/insights", get(insights::read)).route("/mail/v1/manage/mail/test", post(send::now)).route("/mail/v1/manage/mail/send", post(send::now)).route("/mail/v1/manage/mail/render", post(templates::preview))
        .route("/mail/v1/manage/mail/kit", get(templates::kit).put(templates::save_kit)).route("/mail/v1/manage/mail/templates/usage", get(templates::usage))
        .route("/mail/v1/manage/mail-templates", get(templates::list).post(templates::create)).route("/mail/v1/manage/mail-templates/{name}", get(templates::one).put(templates::replace)).route("/mail/v1/manage/mail-templates/{name}", delete(templates::remove))
        .route("/mail/v1/manage/mail-templates/{name}/publish", post(templates::publish)).route("/mail/v1/manage/mail-templates/{name}/rename", post(templates::rename)).route("/mail/v1/manage/mail-templates/{name}/versions", get(templates::versions))
        .route("/mail/v1/manage/mail-templates/{name}/versions/{number}", get(templates::version)).route("/mail/v1/manage/mail-templates/{name}/versions/{number}/restore", post(templates::restore))
        .layer(DefaultBodyLimit::max(MOST_BODY)).layer(Extension(mail)))
}
/// Reads the provider again when it changed, here or on another server, and lets go of old messages.
async fn look_after(mail: Arc<Mail>, mut news: tokio::sync::broadcast::Receiver<String>) {
    let mut hour = tokio::time::interval(Duration::from_secs(3600));
    loop {
        let changed = tokio::select! {
            word = news.recv() => match word { Ok(word) => word.is_empty() || word == "mail" || word == "functions:env", Err(RecvError::Lagged(_)) => true, Err(RecvError::Closed) => return },
            _ = hour.tick() => false,
        };
        let Some(app) = mail.app.upgrade() else { return };
        let done = if changed { mail.read_again(&app).await } else {
            async { app.db().await?.execute("DELETE FROM mail.messages WHERE created_at < now() - make_interval(days => $1) AND status NOT IN ('queued', 'scheduled', 'sending')", &[&KEPT_DAYS]).await?; Ok(()) }.await
        };
        if let Err(error) = done { let error: kernel::Error = error; tracing::warn!(error = error.message, "mail could not be looked after"); }
    }
}
