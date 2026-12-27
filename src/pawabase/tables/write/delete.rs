//! The statement that deletes a row.

use crate::engine::{
    Result,
    catalog::{Operation, Table},
    policy::{Where, ident},
};

use crate::tables::{
    query::{builder::QueryBuilder, one::key_condition},
    write::returning::change_cause,
};

/// The statement that deletes a row, if the policy lets the caller.
pub fn delete_row(asking: &mut QueryBuilder, table: &Table, id: &str) -> Result<String> {
    let rule = match asking.allowed(table, Operation::Delete, "t")? {
        Where::All => String::new(),
        Where::None => return Err(asking.refused()),
        Where::If(sql) => format!(" AND {sql}"),
    };
    let key = key_condition(asking, table, id)?;
    let with = change_cause(asking, table);
    Ok(format!(
        "{} DELETE FROM public.{} AS t{} WHERE {key}{rule} RETURNING ''::text",
        with.as_deref().unwrap_or_default(),
        ident(&table.name),
        if with.is_some() { " USING pb" } else { "" }
    ))
}
