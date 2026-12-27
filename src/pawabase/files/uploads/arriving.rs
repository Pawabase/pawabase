//! The blob of an upload while no file has it yet, and the promise that it is cleaned up.

use ax1s_db::sql;
use std::{path::PathBuf, sync::Arc, time::Duration};

use crate::engine::Result;

use crate::files::state::Files;

/// A blob no file has yet. Dropping it lets go of the bytes, unless they found their place.
pub struct Arriving {
    pub(crate) files: Arc<Files>,
    pub blob: String,
    pub(crate) file: PathBuf,
    pub(crate) placed: bool,
}

impl Arriving {
    /// Someone else writes it, and has until it is due.
    pub fn leave(&mut self) {
        self.placed = true;
    }
}

impl Drop for Arriving {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.file);
        if self.placed {
            return;
        }
        let (files, blob) = (self.files.clone(), std::mem::take(&mut self.blob));
        tokio::spawn(async move {
            // if it was placed after all there is no such row any more
            let _ = files
                .app
                .db
                .run(sql!(
                    "UPDATE files.loose SET arriving = false, due = now() WHERE blob = {blob}"
                ))
                .await;
            files.sweep.notify_one();
        });
    }
}

impl Files {
    /// Writes a new blob down as loose, to be cleared away after `lasts` if nobody places it.
    pub async fn arriving(self: &Arc<Self>, lasts: Duration) -> Result<Arriving> {
        let blob = crate::engine::id();
        self.app
            .db
            .run(sql!(
                "INSERT INTO files.loose (blob, arriving, due) VALUES ({blob}, true, \
                 now() + make_interval(secs => {lasts.as_secs_f64()}))"
            ))
            .await?;
        Ok(Arriving { files: self.clone(), file: self.tmp.join(&blob), blob, placed: false })
    }
}
