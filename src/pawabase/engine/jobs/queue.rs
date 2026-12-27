//! Putting jobs in the queue, and letting go of old ones.

use ax1s_db::{Executor, sql};

use super::{Jobs, NewJob};
use crate::engine::{App, Result};

impl Jobs {
    /// Puts a job in the queue; pass a transaction to queue it only if that goes through. Gives
    /// back its id, or nothing when it was there already.
    ///
    /// Call [`Jobs::wake`] once it is committed.
    pub async fn enqueue(db: &dyn Executor, job: &NewJob) -> Result<Option<String>> {
        let id = crate::engine::id();
        let made = db
            .run(sql!("INSERT INTO pb.jobs (id, kind, target, payload, started_by, event_id, depth,
                    unique_key, due_at, max_attempts)
                VALUES ({id}, {job.kind}, {job.target}, {job.payload}, {job.started_by}, {job.event_id}, {job.depth}, {job.unique_key}, coalesce({job.due_at}, now()), {job.max_attempts})
                ON CONFLICT (kind, target, unique_key) WHERE unique_key IS NOT NULL DO NOTHING"))
            .await?;
        Ok((made == 1).then_some(id))
    }

    /// Lets go of what is old: jobs, and with them events, ended sessions and the audit log.
    /// Failures are kept longer, to be looked at and run again.
    pub async fn sweep(app: &App) -> crate::engine::Result<()> {
        let db = &app.db;
        db.script(
            "DELETE FROM pb.jobs WHERE finished_at < now()
                    - CASE WHEN state = 'failed' THEN interval '30 days' ELSE interval '7 days' END;
                DELETE FROM pb.events WHERE sent_at < now() - interval '7 days';
                DELETE FROM pb.revoked WHERE until < now();
                DELETE FROM pb.audit WHERE at < now() - interval '90 days'",
        )
        .await?;
        Ok(())
    }
}
