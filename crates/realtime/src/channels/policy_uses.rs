//! Which of the project's policies the rules use. A policy in use cannot be deleted.

use deadpool_postgres::GenericClient;
use kernel::{App, Result};

use crate::channels::rule::Rule;

/// The parts of a rule, in the order of its policies.
const POLICY_PARTS: [&str; 4] = ["subscribe", "publish", "presence", "history"];

/// The names under which a rule's policies are written down.
fn policy_places(pattern: &str) -> Vec<String> {
    POLICY_PARTS
        .iter()
        .map(|part| format!("realtime:{pattern}.{part}"))
        .collect()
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
    pub async fn write_uses(&self, client: &impl GenericClient) -> Result<()> {
        forget_uses(client, &self.pattern).await?;
        let own = [true, true, self.presence.is_some(), self.history.is_some()];
        for ((place, cond), _) in policy_places(&self.pattern)
            .iter()
            .zip(&self.conds)
            .zip(own)
            .filter(|(_, own)| *own)
        {
            for policy in cond.policies() {
                client
                    .execute(
                        "INSERT INTO pb.policy_uses (place, policy) VALUES ($1, $2) ON \
                         CONFLICT DO NOTHING",
                        &[place, &policy],
                    )
                    .await?;
            }
        }
        Ok(())
    }
}

/// A rule is gone, or about to be written again: it uses no policy any more.
pub async fn forget_uses(client: &impl GenericClient, pattern: &str) -> Result<()> {
    client
        .execute(
            "DELETE FROM pb.policy_uses WHERE place = ANY($1)",
            &[&policy_places(pattern)],
        )
        .await?;
    Ok(())
}
