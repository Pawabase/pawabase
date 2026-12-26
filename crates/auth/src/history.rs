//! What happened to accounts: signing in, failing to, and changes to how one signs in.

use deadpool_postgres::GenericClient;
use kernel::{Ctx, Result, trace};
use serde_json::json;

use crate::users::User;

/// Something that happened. `reason` says why it was refused.
pub struct Entry<'a> {
    pub kind: &'a str,
    pub method: &'a str,
    pub user: Option<&'a str>,
    pub email: Option<&'a str>,
    pub reason: Option<&'a str>,
}

impl<'a> Entry<'a> {
    /// About a known person.
    pub fn of(kind: &'a str, method: &'a str, user: &'a User) -> Self {
        Self {
            kind,
            method,
            user: Some(&user.id),
            email: user.email.as_deref(),
            reason: None,
        }
    }

    /// The same, with why it was refused.
    pub fn because(self, reason: &'a str) -> Self {
        Self {
            reason: Some(reason),
            ..self
        }
    }
}

/// Writes it to `auth.history`, and to the server's log.
pub async fn note(
    client: &impl GenericClient,
    ctx: &Ctx,
    success: bool,
    entry: Entry<'_>,
) -> Result<()> {
    trace::say(trace::Line {
        user: entry.user.map(Into::into),
        action: Some(format!("auth.{}", entry.kind)),
        fields: json!({
            "method": entry.method,
            "success": success,
            "reason": entry.reason,
            "ip": ctx.ip,
        }),
        ..trace::line(
            "auth",
            if success { "info" } else { "warning" },
            format!(
                "{}{}{}",
                entry.kind.replace('_', " "),
                if success { "" } else { " refused" },
                entry.email.map(|e| format!(": {e}")).unwrap_or_default()
            ),
        )
    });
    let sql = client
        .prepare_cached(
            "INSERT INTO auth.history (user_id, email, kind, method, success, reason, ip, \
                user_agent) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        )
        .await?;
    client
        .execute(
            &sql,
            &[
                &entry.user,
                &entry.email,
                &entry.kind,
                &entry.method,
                &success,
                &entry.reason,
                &ctx.ip,
                &ctx.agent,
            ],
        )
        .await?;
    Ok(())
}
