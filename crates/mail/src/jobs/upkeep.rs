//! Looking after the mail part while the server runs.

use std::{sync::Arc, time::Duration};

use kernel::{App, Error, Result};
use tokio::sync::broadcast::{Receiver, error::RecvError};

use crate::state::Mail;

/// How long what was sent is kept.
const KEPT_DAYS: i32 = 90;

/// Reads the provider again when it changed, here or on another server, and once an hour lets go of
/// old messages. Ends when the application is gone.
pub async fn look_after(mail: Arc<Mail>, mut news: Receiver<String>) {
    let mut hour = tokio::time::interval(Duration::from_secs(3600));
    loop {
        let changed = tokio::select! {
            word = news.recv() => match word {
                Ok(word) => concerns_us(&word),
                // too much happened at once to hear all of it: anything may have changed
                Err(RecvError::Lagged(_)) => true,
                Err(RecvError::Closed) => return,
            },
            _ = hour.tick() => false,
        };
        let Some(app) = mail.app.upgrade() else {
            return;
        };
        let done = if changed {
            mail.read_again(&app).await
        } else {
            forget_old(&app).await
        };
        if let Err(Error { message, .. }) = done {
            tracing::warn!(error = message, "mail could not be looked after");
        }
    }
}

/// Whether a piece of news is about the provider or about secrets it may refer to. An empty word
/// means that the connection which carries news was lost for a while.
fn concerns_us(word: &str) -> bool {
    word.is_empty() || word == "mail" || word == "functions:env"
}

/// Deletes messages past their time. What still waits to be sent stays, however old it is.
async fn forget_old(app: &App) -> Result<()> {
    let sql = "DELETE FROM mail.messages WHERE created_at < now() - make_interval(days => \
        $1) AND status NOT IN ('queued', 'scheduled', 'sending')";
    app.db().await?.execute(sql, &[&KEPT_DAYS]).await?;
    Ok(())
}
