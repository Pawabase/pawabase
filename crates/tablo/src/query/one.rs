//! One row by its primary key.

use kernel::{
    Error, Result,
    catalog::{Operation, Table},
    policy::{Kind, Where, ident},
};

use crate::query::{address::RowQuery, builder::QueryBuilder};

/// The query for one row.
pub fn get_row(
    asking: &mut QueryBuilder,
    table: &Table,
    id: &str,
    ask: &RowQuery,
) -> Result<String> {
    let key = key_condition(asking, table, id)?;
    let rule = match asking.allowed(table, Operation::Get, "t")? {
        Where::All => String::new(),
        Where::None => return Err(asking.refused()),
        Where::If(sql) => format!(" AND {sql}"),
    };
    let row = asking.row(table, "t", ask.select.as_deref(), &ask.expand)?;
    Ok(format!(
        "SELECT ({row})::text FROM public.{} t WHERE {key}{rule}",
        ident(&table.name)
    ))
}

/// `t.id = $n`. An id the field could not hold is one that does not exist.
pub fn key_condition(asking: &mut QueryBuilder, table: &Table, id: &str) -> Result<String> {
    let name = table.primary_key.as_ref().ok_or_else(|| {
        Error::invalid(format!(
            "{} has no primary key, so its rows have no address.",
            table.name
        ))
    })?;
    let ty = &table.column(name).ok_or_else(record_missing)?.ty;
    let place = asking
        .params
        .text(Kind::of(ty).parse(id).ok_or_else(record_missing)?);
    Ok(format!("t.{} = ({place})::{ty}", ident(name)))
}

/// The answer for a row that is not there, or not theirs to see.
pub fn record_missing() -> Error {
    Error::not_found("There is no such record.")
}

/// What was found, or a 404.
pub fn or_missing<T>(found: Option<T>) -> Result<T> {
    found.ok_or_else(record_missing)
}
