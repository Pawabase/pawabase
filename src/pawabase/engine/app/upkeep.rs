//! What is done again and again beside the requests, such as letting go of what is old. The times
//! are kept by `ax1s-scheduler`.

use std::{
    future::Future,
    sync::{Arc, Mutex, PoisonError},
};

use ax1s_scheduler::Scheduler;

use super::App;
use crate::engine::Result;

/// What was asked for so far. Taken when the work begins.
pub(super) struct Upkeep(Mutex<Option<Scheduler>>);

impl Default for Upkeep {
    fn default() -> Self {
        Self(Mutex::new(Some(Scheduler::new())))
    }
}

impl App {
    /// Does something every so often, `"15m"` for example, from [`App::work`] on and for as long as
    /// the application is there. A failure is logged, and the next time comes all the same.
    ///
    /// Every server of a project does it, so it has to be something that may happen twice.
    pub fn every<F, Fut>(self: &Arc<Self>, time: &'static str, name: &'static str, task: F)
    where
        F: Fn(Arc<App>) -> Fut + Send + Sync + 'static,
        Fut: Future<Output = Result<()>> + Send + 'static,
    {
        let (app, task) = (Arc::downgrade(self), Arc::new(task));
        let mut plan = self.upkeep.0.lock().unwrap_or_else(PoisonError::into_inner);
        let Some(all) = plan.take() else {
            tracing::error!(name, "too late: the work has begun");
            return;
        };
        *plan = Some(all.every(time, name, move || {
            let (app, task) = (app.clone(), task.clone());
            async move {
                let Some(app) = app.upgrade() else { return Ok(()) };
                task(app).await.map_err(|error| ax1s_core::Error::internal(error.message))
            }
        }));
    }

    /// Starts all of it.
    pub(super) fn keep_up(&self) {
        let plan = self.upkeep.0.lock().unwrap_or_else(PoisonError::into_inner).take();
        if let Some(Err(error)) = plan.map(Scheduler::start) {
            tracing::error!(?error, "nothing is tidied up");
        }
    }
}
