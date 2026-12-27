//! Whether a condition can be a policy.

use crate::engine::{
    App, Result,
    policy::{Cond, Policies},
};
use serde_json::Value;

/// Reads a condition, and refuses one that names what is not there or itself.
pub(crate) fn check_condition(app: &App, name: &str, condition: &Value) -> Result<()> {
    let cond = Cond::read(condition)?;
    let mut all: Policies = app.catalog().policies.clone();
    all.insert(name.to_owned(), cond);
    // every policy is followed to its end: one that is missing, or a circle, is an error here
    all[name].fields(&all)?;
    Ok(())
}

/// Whether a condition names a policy, as itself or inside.
pub(crate) fn mentions(value: &Value, name: &str) -> bool {
    Cond::read(value).is_ok_and(|c| c.policies().contains(&name))
}
