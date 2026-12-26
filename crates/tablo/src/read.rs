//! Reading rows: what is asked and what the policy allows, in one query that gives back JSON.

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use kernel::{Ctx, Error, Result, catalog::{Catalog, Operation, Table}, policy::{Params, Where, ident}};
use serde_json::Value;
use crate::ask::{Ask, Expand, field, filter, searched, words};

/// Most rows brought along for each row.
const MOST_ALONG: i64 = 100;

/// Who is asking, and about what: held while a query is put together.
pub struct Asking<'a> { pub catalog: &'a Catalog, pub ctx: &'a Ctx, pub about: Value, pub service: bool, pub params: Params, aliases: usize }
impl<'a> Asking<'a> {
    pub fn new(catalog: &'a Catalog, ctx: &'a Ctx) -> Self { Self { catalog, ctx, about: ctx.policy_context(), service: ctx.is_service(), params: Params::default(), aliases: 0 } }
    /// What the policy leaves of a table for this caller.
    pub fn allowed(&mut self, table: &Table, operation: Operation, alias: &str) -> Result<Where> {
        if self.service { return Ok(Where::All); }
        match table.rules.of(operation) { None => Ok(Where::None), Some(cond) => Ok(cond.to_sql(&self.about, &self.catalog.policies, table, alias, &mut self.params)?) }
    }
    /// The answer when a policy leaves nothing at all.
    pub fn refused(&self) -> Error { if self.ctx.caller.is_none() { Error::unauthorized("Sign in to do that.").code("not_signed_in") } else { Error::forbidden("You may not do that.") } }

    /// One row of `alias` as JSON.
    pub fn row(&mut self, table: &Table, alias: &str, select: Option<&[String]>, expand: &[Expand]) -> Result<String> {
        let hidden = &table.settings.hidden;
        if select.is_none() && expand.is_empty() && (self.service || hidden.is_empty()) { return Ok(format!("row_to_json({alias})")); }
        let mut fields: Vec<String> = match select {
            None => table.columns.iter().filter(|c| self.service || !hidden.contains(&c.name)).map(|c| format!("{alias}.{}", ident(&c.name))).collect(),
            Some(names) => {
                let mut wanted: Vec<&str> = Vec::new();
                for name in table.primary_key.iter().chain(names) { let c = field(table, name, self.service)?; if !wanted.contains(&c.name.as_str()) { wanted.push(&c.name); } }
                wanted.iter().map(|n| format!("{alias}.{}", ident(n))).collect()
            }
        };
        for along in expand { fields.push(format!("{} AS {}", self.along(table, alias, along)?, ident(&along.name))); }
        self.aliases += 1;
        Ok(format!("(SELECT row_to_json(x{0}) FROM (SELECT {1}) x{0})", self.aliases, fields.join(", ")))
    }
    /// What a row points at (one, or null), or what points at it (a list). Each by its own table's policy.
    fn along(&mut self, table: &Table, alias: &str, along: &Expand) -> Result<String> {
        let name = along.name.as_str();
        self.aliases += 1;
        let inner = format!("e{}", self.aliases);
        let to_one = table.links.iter().find(|l| l.column == name || l.column.strip_suffix("_id") == Some(name)).or_else(|| table.links.iter().find(|l| l.table == name));
        if let Some(link) = to_one.filter(|l| self.service || !table.settings.hidden.contains(&l.column)) {
            let target = self.catalog.table(&link.table)?;
            let Some(rule) = self.rule(target, Operation::Get, &inner)? else { return Ok("NULL::json".into()) };
            let row = self.row(target, &inner, None, &along.inside)?;
            return Ok(format!("(SELECT {row} FROM public.{} {inner} WHERE {inner}.{} = {alias}.{}{rule} LIMIT 1)", ident(&target.name), ident(&link.to), ident(&link.column)));
        }
        // `comments`, or `comments!author_id` when more than one field points here
        let (other, by) = name.split_once('!').map_or((name, None), |(t, c)| (t, Some(c)));
        let target = self.catalog.table(other).ok().and_then(|t| Some((t, t.links.iter().find(|l| l.table == table.name && by.is_none_or(|b| b == l.column))?)));
        let Some((target, link)) = target.filter(|(t, l)| self.service || !t.settings.hidden.contains(&l.column)) else { return Err(Error::invalid(format!("{} has nothing called \"{name}\" to expand.", table.name)).code("unknown_relation")) };
        let Some(rule) = self.rule(target, Operation::List, &inner)? else { return Ok("'[]'::json".into()) };
        let row = self.row(target, &inner, None, &along.inside)?;
        let order = target.primary_key.as_ref().map(|k| format!(" ORDER BY {inner}.{}", ident(k))).unwrap_or_default();
        Ok(format!("(SELECT coalesce(json_agg(r{inner}.j), '[]'::json) FROM (SELECT {row} AS j FROM public.{} {inner} WHERE {inner}.{} = {alias}.{}{rule}{order} LIMIT {MOST_ALONG}) r{inner})", ident(&target.name), ident(&link.column), ident(&link.to)))
    }
    /// A policy as ` AND ...`, or nothing when it leaves no rows.
    fn rule(&mut self, table: &Table, operation: Operation, alias: &str) -> Result<Option<String>> {
        // a table that says nothing about reading one row is read by the rule for reading many, and the other way round
        let other = if operation == Operation::Get { Operation::List } else { Operation::Get };
        let operation = if table.settings.operations.contains_key(&operation) { operation } else { other };
        Ok(match self.allowed(table, operation, alias)? { Where::All => Some(String::new()), Where::None => None, Where::If(sql) => Some(format!(" AND {sql}")) })
    }
}

/// The query for a page of rows. Gives back `(rows as JSON, how many, how many in all or null, the last row's place)`.
pub fn list(asking: &mut Asking, table: &Table, ask: &Ask) -> Result<String> {
    let mut wheres = match asking.allowed(table, Operation::List, "t")? { Where::All => vec![], Where::None => return Err(asking.refused()), Where::If(sql) => vec![sql] };
    for one in &ask.filters { wheres.push(filter(table, "t", one, asking.service, &mut asking.params)?); }
    if let Some(text) = &ask.search {
        let vector = searched(table, "t").ok_or_else(|| Error::invalid(format!("{} has no fields to search in.", table.name)).code("not_searchable"))?;
        match words(text) { Some(words) => { let place = asking.params.text(words); wheres.push(format!("{vector} @@ to_tsquery('simple', {place})")); } None => wheres.push("false".into()) }
    }
    let counted = if ask.count { format!("(SELECT count(*) FROM public.{} t{})", ident(&table.name), clause(&wheres)) } else { "NULL::bigint".into() };
    let mut order: Vec<(String, bool)> = Vec::new();
    for (name, down) in &ask.sort { let name = &field(table, name, asking.service)?.name; if !order.iter().any(|(n, _)| n == name) { order.push((name.clone(), *down)); } }
    // always an order that is the same twice, or a row could be on two pages
    if let Some(key) = &table.primary_key && !order.iter().any(|(n, _)| n == key) { let down = order.last().is_some_and(|(_, d)| *d); order.push((key.clone(), down)); }
    let mut offset = String::new();
    if let Some(cursor) = &ask.cursor {
        if table.primary_key.is_none() { return Err(Error::invalid("A table without a primary key has no cursors.")); }
        if !cursor.is_empty() { let after = after(asking, table, &order, cursor)?; wheres.push(after); }
    } else if ask.page > 1 { offset = format!(" OFFSET {}", (ask.page - 1) * ask.per_page); }
    let place = if ask.cursor.is_some() { format!("jsonb_build_array({})::text", order.iter().map(|(n, _)| format!("t.{}::text", ident(n))).collect::<Vec<_>>().join(", ")) } else { "NULL::text".into() };
    let sorted: Vec<String> = order.iter().map(|(n, down)| format!("t.{}{}", ident(n), if *down { " DESC" } else { "" })).collect();
    let sorted = if sorted.is_empty() { String::new() } else { format!(" ORDER BY {}", sorted.join(", ")) };
    let row = asking.row(table, "t", ask.select.as_deref(), &ask.expand)?;
    // the page is picked first: Postgres would otherwise make JSON of every row it sorts
    Ok(format!("SELECT coalesce(json_agg(r.j), '[]'::json)::text, count(*), {counted}, (array_agg(r.k))[count(*)::int] FROM (SELECT {row} AS j, {place} AS k FROM (SELECT t.* FROM public.{} t{}{sorted} LIMIT {}{offset}) t) r", ident(&table.name), clause(&wheres), ask.per_page))
}
pub fn clause(wheres: &[String]) -> String { if wheres.is_empty() { String::new() } else { format!(" WHERE {}", wheres.join(" AND ")) } }

/// Rows after the one a cursor names. Nulls sort as Postgres sorts them: last going up, first going down.
fn after(asking: &mut Asking, table: &Table, order: &[(String, bool)], cursor: &str) -> Result<String> {
    let bad = || Error::invalid("That cursor is not one of ours for this order.").code("invalid_cursor");
    let values: Vec<Option<String>> = serde_json::from_slice(&B64.decode(cursor).map_err(|_| bad())?).map_err(|_| bad())?;
    if values.len() != order.len() { return Err(bad()); }
    let mut ways = Vec::new();
    let mut same: Vec<String> = Vec::new();
    for ((name, down), value) in order.iter().zip(values) {
        let c = table.column(name).ok_or_else(bad)?;
        let column = format!("t.{}", ident(name));
        let (beyond, equal) = match value {
            None => (down.then(|| format!("{column} IS NOT NULL")), format!("{column} IS NULL")),
            Some(text) => {
                let place = asking.params.text(kernel::policy::Kind::of(&c.ty).parse(&text).ok_or_else(bad)?);
                let value = format!("({place})::{}", c.ty);
                (Some(if *down { format!("{column} < {value}") } else if c.nullable { format!("({column} > {value} OR {column} IS NULL)") } else { format!("{column} > {value}") }), format!("{column} = {value}"))
            }
        };
        if let Some(beyond) = beyond { ways.push(same.iter().cloned().chain([beyond]).collect::<Vec<_>>().join(" AND ")); }
        same.push(equal);
    }
    Ok(if ways.is_empty() { "false".into() } else { format!("({})", ways.iter().map(|w| format!("({w})")).collect::<Vec<_>>().join(" OR ")) })
}
pub fn cursor(place: &str) -> String { B64.encode(place) }

/// The query for one row.
pub fn get(asking: &mut Asking, table: &Table, id: &str, ask: &Ask) -> Result<String> {
    let key = key(asking, table, id)?;
    let rule = match asking.allowed(table, Operation::Get, "t")? { Where::All => String::new(), Where::None => return Err(asking.refused()), Where::If(sql) => format!(" AND {sql}") };
    let row = asking.row(table, "t", ask.select.as_deref(), &ask.expand)?;
    Ok(format!("SELECT ({row})::text FROM public.{} t WHERE {key}{rule}", ident(&table.name)))
}
/// `t.id = $n`. An id the field could not hold is one that does not exist.
pub fn key(asking: &mut Asking, table: &Table, id: &str) -> Result<String> {
    let name = table.primary_key.as_ref().ok_or_else(|| Error::invalid(format!("{} has no primary key, so its rows have no address.", table.name)))?;
    let ty = &table.column(name).ok_or_else(missing)?.ty;
    let place = asking.params.text(kernel::policy::Kind::of(ty).parse(id).ok_or_else(missing)?);
    Ok(format!("t.{} = ({place})::{ty}", ident(name)))
}
pub fn missing() -> Error { Error::not_found("There is no such record.") }
