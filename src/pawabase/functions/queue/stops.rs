//! Taking a run out of the queue, or stopping it while it runs.

use std::sync::Arc;
use std::time::Duration;

use crate::engine::{App, Error, Result};

use crate::functions::state::{lock, of};

/// Cancels a run. The server that runs it is told, whichever one that is.
pub async fn cancel(app: &App, id: &str, kind: &str) -> Result<()> {
    let done = app
        .db()
        .await?
        .execute(
            "UPDATE pb.jobs SET state = 'cancelled', finished_at = \
             now(), locked_until = NULL WHERE id = $1 AND kind = $2 AND state IN ('waiting', \
             'running')",
            &[&id, &kind],
        )
        .await?;
    if done == 0 {
        return Err(Error::conflict("It is not waiting or running.").code("finished"));
    }
    app.tell(&format!("functions:stop:{id}")).await
}

/// Ends a run here that was cancelled, on whichever server that was asked.
pub async fn hear_stops(app: Arc<App>) {
    let mut news = app.news.subscribe();
    loop {
        match news.recv().await {
            Ok(word) => {
                if let (Some(id), Ok(functions)) = (word.strip_prefix("functions:stop:"), of(&app))
                    && let Some(stop) = lock(&functions.stops).get(id)
                {
                    stop.notify_one();
                }
            }
            Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => {
                tokio::time::sleep(Duration::from_millis(10)).await
            }
            Err(_) => return,
        }
    }
}
