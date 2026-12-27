//! Looking after the mail part while the server runs.

use ax1s_db::Sql;
use std::sync::Arc;

use crate::engine::{App, Error, Result};
use tokio::sync::broadcast::{Receiver, error::RecvError};

use crate::mail::state::Mail;

/// How long what was sent is kept.
const KEPT_DAYS: i32 = 90;

/// Reads the provider again when it changed, here or on another server. Ends when the application
/// is gone.
pub async fn look_after(mail: Arc<Mail>, mut news: Receiver<String>) {
    loop {
        match news.recv().await {
            Ok(word) if !concerns_us(&word) => continue,
            // too much happened at once to hear all of it: anything may have changed
            Ok(_) | Err(RecvError::Lagged(_)) => {}
            Err(RecvError::Closed) => return,
        }
        let Some(app) = mail.app.upgrade() else {
            return;
        };
        if let Err(Error { message, .. }) = mail.read_again(&app).await {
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
pub async fn forget_old(app: &App) -> Result<()> {
    let sql = "DELETE FROM mail.messages WHERE created_at < now() - make_interval(days => \
        $1) AND status NOT IN ('queued', 'scheduled', 'sending')";
    app.db.run(Sql::numbered(sql, &[&KEPT_DAYS])).await?;
    Ok(())
}
