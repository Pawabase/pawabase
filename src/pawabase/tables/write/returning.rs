//! What every changing statement carries: who made the change, and the row if its writer may
//! have it.

use crate::engine::{Result, catalog::Table, policy::Where};

use crate::tables::query::{address::Expansion, builder::QueryBuilder};

/// Who makes a change and why, for the event it becomes: ` pb AS (...)` and what joins it.
pub(crate) fn change_cause(asking: &mut QueryBuilder, table: &Table) -> Option<String> {
    table.settings.events.then(|| {
        let place = asking.params.text(asking.ctx.cause());
        format!("WITH pb AS MATERIALIZED (SELECT set_config('pb.context', {place}, true))")
    })
}

/// The row, if its writer may have it.
pub(crate) fn returned_row(
    asking: &mut QueryBuilder,
    table: &Table,
    rule: &Where,
    expand: &[Expansion],
    select: Option<&[String]>,
) -> Result<String> {
    let row = asking.row(table, "t", select, expand)?;
    Ok(match rule {
        Where::All => format!("({row})::text"),
        Where::None => "pb.deny()::text".into(),
        Where::If(sql) => format!("CASE WHEN {sql} THEN ({row})::text ELSE pb.deny()::text END"),
    })
}
