//! The `mail.templates` and `mail.versions` tables.

use deadpool_postgres::GenericClient;
use kernel::{Ctx, Error, Result, app::audit};
use serde_json::Value;

/// A template as the API shows it: the whole row.
pub const ROW: &str = "to_jsonb(t)";

/// The kit without the column that keeps it to one row.
pub const KIT: &str = "to_jsonb(k) - 'one'";

/// The answer when a name names no template.
pub fn gone(name: &str) -> Error {
    Error::not_found(format!("There is no mail template called \"{name}\"."))
}

/// One template, or a 404.
pub async fn find(client: &impl GenericClient, name: &str) -> Result<Value> {
    Ok(client
        .query_opt(
            &format!("SELECT {ROW} FROM mail.templates t WHERE name = $1"),
            &[&name],
        )
        .await?
        .ok_or_else(|| gone(name))?
        .get(0))
}

/// Writes a change to the audit log.
pub async fn note(
    client: &impl GenericClient,
    ctx: &Ctx,
    what: &str,
    name: &str,
    more: Value,
) -> Result<()> {
    audit(client, ctx, &format!("mail-templates.{what}"), name, more).await
}

/// One version of a template with its contents, or a 404.
pub async fn old(client: &impl GenericClient, name: &str, number: i32) -> Result<Value> {
    Ok(client
        .query_opt(
            "SELECT to_jsonb(v) || jsonb_build_object('template', t.name) \
                FROM mail.versions v JOIN mail.templates t ON t.id = v.template \
                WHERE t.name = $1 AND v.number = $2",
            &[&name, &number],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such version."))?
        .get(0))
}
