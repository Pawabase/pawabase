//! Writing down who changed what.

use deadpool_postgres::GenericClient;
use serde_json::{Value, json};

use crate::engine::{Ctx, trace};

/// Writes a change to the audit log.
///
/// Every address that changes the project calls this. `action` is what was done, as `thing.done`
/// (`key.revoked`); `target` is what to. `details` is shown in Studio, so never put a secret in it.
///
/// Pass the transaction the change is made in, if there is one: then neither is there without the
/// other.
pub async fn audit(
    client: &impl GenericClient,
    ctx: &Ctx,
    action: &str,
    target: &str,
    details: Value,
) -> crate::engine::Result<()> {
    let fields = json!({"target": target, "by": ctx.actor(), "details": &details});
    trace::say(trace::Line {
        action: Some(action.into()),
        fields,
        ..trace::line("control", "info", format!("{action} {target}"))
    });
    client
        .execute(
            "INSERT INTO pb.audit (actor, action, target, details, ip)
            VALUES ($1, $2, $3, $4, $5)",
            &[&ctx.actor(), &action, &target, &details, &ctx.ip],
        )
        .await?;
    Ok(())
}
