//! The query for a page of rows.

use kernel::{
    Error, Result,
    catalog::{Operation, Table},
    policy::{Where, ident},
};

use crate::query::{
    address::RowQuery,
    builder::QueryBuilder,
    cursor::after_cursor,
    filter::{filter_sql, visible_field},
    search::{search_vector, search_words},
};

/// The query for a page of rows. Gives back `(rows as JSON, how many, how many in all or null,
/// the last row's place)`.
pub fn list_rows(asking: &mut QueryBuilder, table: &Table, ask: &RowQuery) -> Result<String> {
    let mut wheres = match asking.allowed(table, Operation::List, "t")? {
        Where::All => vec![],
        Where::None => return Err(asking.refused()),
        Where::If(sql) => vec![sql],
    };
    for one in &ask.filters {
        wheres.push(filter_sql(
            table,
            "t",
            one,
            asking.service,
            &mut asking.params,
        )?);
    }
    if let Some(text) = &ask.search {
        let vector = search_vector(table, "t").ok_or_else(|| {
            Error::invalid(format!("{} has no fields to search in.", table.name))
                .code("not_searchable")
        })?;
        match search_words(text) {
            Some(words) => {
                let place = asking.params.text(words);
                wheres.push(format!("{vector} @@ to_tsquery('simple', {place})"));
            }
            None => wheres.push("false".into()),
        }
    }
    let counted = if ask.count {
        format!(
            "(SELECT count(*) FROM public.{} t{})",
            ident(&table.name),
            where_clause(&wheres)
        )
    } else {
        "NULL::bigint".into()
    };
    let mut order: Vec<(String, bool)> = Vec::new();
    for (name, down) in &ask.sort {
        let name = &visible_field(table, name, asking.service)?.name;
        if !order.iter().any(|(n, _)| n == name) {
            order.push((name.clone(), *down));
        }
    }
    // always an order that is the same twice, or a row could be on two pages
    if let Some(key) = &table.primary_key
        && !order.iter().any(|(n, _)| n == key)
    {
        let down = order.last().is_some_and(|(_, d)| *d);
        order.push((key.clone(), down));
    }
    let mut offset = String::new();
    if let Some(cursor) = &ask.cursor {
        if table.primary_key.is_none() {
            return Err(Error::invalid(
                "A table without a primary key has no cursors.",
            ));
        }
        if !cursor.is_empty() {
            let after = after_cursor(asking, table, &order, cursor)?;
            wheres.push(after);
        }
    } else if ask.page > 1 {
        offset = format!(" OFFSET {}", (ask.page - 1) * ask.per_page);
    }
    let place = if ask.cursor.is_some() {
        format!(
            "jsonb_build_array({})::text",
            order
                .iter()
                .map(|(n, _)| format!("t.{}::text", ident(n)))
                .collect::<Vec<_>>()
                .join(", ")
        )
    } else {
        "NULL::text".into()
    };
    let sorted: Vec<String> = order
        .iter()
        .map(|(n, down)| format!("t.{}{}", ident(n), if *down { " DESC" } else { "" }))
        .collect();
    let sorted = if sorted.is_empty() {
        String::new()
    } else {
        format!(" ORDER BY {}", sorted.join(", "))
    };
    let row = asking.row(table, "t", ask.select.as_deref(), &ask.expand)?;
    // the page is picked first: Postgres would otherwise make JSON of every row it sorts
    Ok(format!(
        "SELECT coalesce(json_agg(r.j), '[]'::json)::text, count(*), \
         {counted}, (array_agg(r.k))[count(*)::int] FROM (SELECT {row} AS \
         j, {place} AS k FROM (SELECT t.* FROM public.{} t{}{sorted} \
         LIMIT {}{offset}) t) r",
        ident(&table.name),
        where_clause(&wheres),
        ask.per_page
    ))
}

/// The conditions as ` WHERE …`, or nothing when there are none.
pub fn where_clause(wheres: &[String]) -> String {
    if wheres.is_empty() {
        String::new()
    } else {
        format!(" WHERE {}", wheres.join(" AND "))
    }
}
