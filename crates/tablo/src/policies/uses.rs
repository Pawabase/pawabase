//! Everywhere a policy is used. One in use cannot be deleted.

use kernel::{App, Result, catalog::Rule};
use serde_json::json;

use crate::policies::check::mentions;

/// Every place that names a policy: tables by our own list, buckets and channels by what other
/// parts left in `pb.policy_uses`.
pub(crate) fn tables_and_places_using(
    app: &App,
    elsewhere: &[(String, String)],
    name: &str,
) -> Vec<String> {
    let mut all: Vec<String> = Vec::new();
    for table in app.catalog().tables.values() {
        for (operation, rule) in &table.settings.operations {
            if let Rule::Policy(p) = rule
                && mentions(p, name)
            {
                all.push(format!(
                    "{}.{}",
                    table.name,
                    json!(operation).as_str().unwrap_or_default()
                ));
            }
        }
    }
    all.extend(
        elsewhere
            .iter()
            .filter(|(p, _)| p == name)
            .map(|(_, place)| place.clone()),
    );
    all.sort();
    all
}

/// What other parts of the server wrote down: `(policy, place)`.
pub(crate) async fn places_elsewhere(app: &App) -> Result<Vec<(String, String)>> {
    Ok(app
        .db()
        .await?
        .query("SELECT policy, place FROM pb.policy_uses", &[])
        .await?
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect())
}
