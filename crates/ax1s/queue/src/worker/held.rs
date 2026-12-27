//! The jobs a worker holds, and keeping them held.

use crate::{
    Store,
    store::{Claim, Taken},
    task::{Life, Stop},
};
use ax1s_core::Id;
use parking_lot::Mutex;
use std::{collections::HashMap, sync::Arc, time::Duration};
use tokio::time::{MissedTickBehavior, interval};

/// How many leases go in one call.
const BATCH: usize = 500;

/// Every job from when it is taken until its end is written down.
#[derive(Default)]
pub struct Held(Mutex<HashMap<Id, (u32, Arc<Life>)>>);

impl Held {
    /// Holds these jobs, with how long each may take.
    pub fn add(&self, jobs: &[Taken], timeout: Duration) -> Vec<Arc<Life>> {
        let mut held = self.0.lock();
        jobs.iter()
            .map(|job| {
                let life = Arc::new(Life::new(job.timeout.unwrap_or(timeout)));
                held.insert(job.claim.id, (job.claim.turn, life.clone()));
                life
            })
            .collect()
    }

    /// Lets go of these. A job this worker took again meanwhile stays.
    pub fn remove(&self, claims: impl Iterator<Item = Claim>) {
        let mut held = self.0.lock();
        for claim in claims {
            if held.get(&claim.id).is_some_and(|(turn, _)| *turn == claim.turn) {
                held.remove(&claim.id);
            }
        }
    }

    /// Stops all that run, to give them back.
    pub fn stop_all(&self) {
        for (_, life) in self.0.lock().values() {
            life.stop(Stop::Closing);
        }
    }

    fn claims(&self) -> Vec<Claim> {
        self.0.lock().iter().map(|(id, (turn, _))| Claim { id: *id, turn: *turn }).collect()
    }

    fn lost(&self, claim: Claim) {
        if let Some((turn, life)) = self.0.lock().get(&claim.id)
            && *turn == claim.turn
        {
            life.stop(Stop::Lost);
        }
    }
}

/// Leases what is held again and again, and stops what is no longer ours.
pub async fn keep(store: Arc<dyn Store>, held: Arc<Held>, lease: Duration) {
    let mut ticks = interval(lease / 3);
    ticks.set_missed_tick_behavior(MissedTickBehavior::Delay);
    ticks.tick().await;
    loop {
        ticks.tick().await;
        for claims in held.claims().chunks(BATCH) {
            match store.extend(claims, lease).await {
                Ok(lost) => lost.into_iter().for_each(|claim| held.lost(claim)),
                Err(error) => tracing::warn!(?error, "cannot hold on to running jobs"),
            }
        }
    }
}
