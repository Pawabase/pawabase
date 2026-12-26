//! Removes bytes that belong to no file.

use std::{
    sync::{Arc, Weak},
    time::{Duration, SystemTime},
};

use anyhow::Result;

use crate::state::Files;

/// Runs until the service is gone: every `every`, and at once when an upload was abandoned.
pub async fn sweep_forever(files: Weak<Files>, every: Duration) {
    let mut round = 0u32;
    loop {
        let Some(now) = files.upgrade() else { return };
        if let Err(error) = now.sweep(round.is_multiple_of(20)).await {
            tracing::warn!(error = %format!("{error:#}"), "could not remove loose files; trying again");
        }
        round = round.wrapping_add(1);
        let _ = tokio::time::timeout(every, now.sweep.notified()).await;
    }
}

impl Files {
    /// Removes the blobs that are due, one at a time.
    ///
    /// Each is asked for once more first: a file may have been copied, and then its bytes have
    /// another owner. With `all`, old shares, old pictures and forgotten uploads go too; that is
    /// every twentieth round.
    pub(crate) async fn sweep(self: &Arc<Self>, all: bool) -> Result<()> {
        let mut client = self.app.db().await?;
        loop {
            let tx = client.transaction().await?;
            let Some(row) = tx
                .query_opt(
                    "SELECT blob FROM files.loose WHERE due < now() ORDER BY due \
                     LIMIT 1 FOR UPDATE SKIP LOCKED",
                    &[],
                )
                .await?
            else {
                break;
            };
            let blob: String = row.get(0);
            // asked once the row is ours: a file that let go of it meanwhile is seen
            let used: bool = tx
                .query_one(
                    "SELECT EXISTS (SELECT FROM files.objects WHERE blob = $1)",
                    &[&blob],
                )
                .await?
                .get(0);
            if !used && let Err(error) = self.store.delete(&blob).await {
                tx.execute(
                    "UPDATE files.loose SET due = now() + interval '10 minutes', \
                     arriving = false WHERE blob = $1",
                    &[&blob],
                )
                .await?;
                tx.commit().await?;
                return Err(error);
            }
            if !used {
                self.forget_pictures(&blob).await;
            }
            tx.execute("DELETE FROM files.loose WHERE blob = $1", &[&blob])
                .await?;
            tx.commit().await?;
        }
        if !all {
            return Ok(());
        }
        client
            .execute(
                "DELETE FROM files.shares WHERE expires_at < now() - interval \
                 '30 days' OR revoked_at < now() - interval '30 days'",
                &[],
            )
            .await?;
        self.trim_pictures().await?;
        // left by a program that was stopped in the middle
        let mut left = tokio::fs::read_dir(&self.tmp).await?;
        while let Some(file) = left.next_entry().await? {
            let old = file
                .metadata()
                .await
                .ok()
                .and_then(|m| m.modified().ok())
                .and_then(|m| SystemTime::now().duration_since(m).ok())
                .is_some_and(|age| age > Duration::from_secs(86_400));
            if old {
                let _ = tokio::fs::remove_file(file.path()).await;
            }
        }
        Ok(())
    }
}
