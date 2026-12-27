//! Letting go of old runs, tries and messages.

use crate::engine::{App, Result};

use crate::functions::webhooks;

pub async fn sweep(app: &App) -> Result<()> {
    app.db
        .script(
            "DELETE FROM fn.calls WHERE at < now() - interval '7 days'; \
             DELETE FROM fn.tries WHERE at < now() - interval '30 days'",
        )
        .await?;
    webhooks::receiving::sweep(app).await
}
