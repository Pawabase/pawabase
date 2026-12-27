//! Which of the project's policies the rules use. A policy in use cannot be deleted.

use crate::engine::{App, Result};
use ax1s_db::{Executor, sql};

use crate::realtime::channels::rule::Rule;

/// The parts of a rule, in the order of its policies.
const POLICY_PARTS: [&str; 4] = ["subscribe", "publish", "presence", "history"];

/// The names under which a rule's policies are written down.
fn policy_places(pattern: &str) -> Vec<String> {
    POLICY_PARTS.iter().map(|part| format!("realtime:{pattern}.{part}")).collect()
}

impl Rule {
    /// The policies it names must exist, and not name each other in a circle.
    pub fn check(&self, app: &App) -> Result<()> {
        let catalog = app.catalog();
        for cond in &self.conds {
            cond.fields(&catalog.policies)?;
        }
        Ok(())
    }

    /// Writes down which policies it uses, so that none of them is deleted.
    pub async fn write_uses(&self, db: &dyn Executor) -> Result<()> {
        forget_uses(db, &self.pattern).await?;
        let own = [true, true, self.presence.is_some(), self.history.is_some()];
        for ((place, cond), _) in
            policy_places(&self.pattern).iter().zip(&self.conds).zip(own).filter(|(_, own)| *own)
        {
            for policy in cond.policies() {
                db.run(sql!(
                    "INSERT INTO pb.policy_uses (place, policy) VALUES ({place}, {policy}) ON \
                         CONFLICT DO NOTHING"
                ))
                .await?;
            }
        }
        Ok(())
    }
}

/// A rule is gone, or about to be written again: it uses no policy any more.
pub async fn forget_uses(db: &dyn Executor, pattern: &str) -> Result<()> {
    db.run(sql!("DELETE FROM pb.policy_uses WHERE place = ANY({policy_places(pattern)})")).await?;
    Ok(())
}
