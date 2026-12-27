//! Letting go of old runs, tries and messages, a few times an hour.

use std::sync::Arc;
use std::time::Duration;

use crate::engine::App;

use crate::functions::webhooks;

/// Lets go of what is old, for as long as the server runs.
pub async fn run(app: Arc<App>) {
    loop {
        tokio::time::sleep(Duration::from_secs(900)).await;
        let done = async {
            app.db()
                .await?
                .batch_execute(
                    "DELETE FROM fn.calls WHERE at < now() - interval '7 days'; \
             DELETE FROM fn.tries WHERE at < now() - interval '30 days'",
                )
                .await?;
            webhooks::receiving::sweep(&app).await
        };
        if let Err(error) = done.await {
            tracing::warn!(%error, "old runs could not be let go of");
        }
    }
}
