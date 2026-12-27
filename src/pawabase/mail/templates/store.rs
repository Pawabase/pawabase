//! The `mail.templates` and `mail.versions` tables.

use crate::engine::{Ctx, Error, Result, app::audit};
use ax1s_db::{Executor, Record, Sql, sql};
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
pub async fn find(db: &dyn Executor, name: &str) -> Result<Value> {
    Ok(db
        .maybe::<Record>(Sql::numbered(
            format!("SELECT {ROW} FROM mail.templates t WHERE name = $1"),
            &[&name],
        ))
        .await?
        .ok_or_else(|| gone(name))?
        .get(0))
}

/// Writes a change to the audit log.
pub async fn note(db: &dyn Executor, ctx: &Ctx, what: &str, name: &str, more: Value) -> Result<()> {
    audit(db, ctx, &format!("mail-templates.{what}"), name, more).await
}

/// One version of a template with its contents, or a 404.
pub async fn old(db: &dyn Executor, name: &str, number: i32) -> Result<Value> {
    Ok(db
        .maybe::<Record>(sql!(
            "SELECT to_jsonb(v) || jsonb_build_object('template', t.name) \
                FROM mail.versions v JOIN mail.templates t ON t.id = v.template \
                WHERE t.name = {name} AND v.number = {number}"
        ))
        .await?
        .ok_or_else(|| Error::not_found("There is no such version."))?
        .get(0))
}
