//! Writing down who changed what.

use ax1s_db::{Executor, sql};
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
    db: &dyn Executor,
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
    db.run(sql!(
        "INSERT INTO pb.audit (actor, action, target, details, ip)
            VALUES ({ctx.actor()}, {action}, {target}, {details}, {ctx.ip})"
    ))
    .await?;
    Ok(())
}
