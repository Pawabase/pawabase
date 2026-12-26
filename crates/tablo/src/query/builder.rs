//! Who is asking, and about what: held while a query is put together.

use kernel::{
    Ctx, Error, Result,
    catalog::{Catalog, Operation, Table},
    policy::{Params, Where, ident},
};
use serde_json::Value;

use crate::query::{address::Expansion, filter::visible_field};

/// Most rows brought along for each row.
const MOST_ALONG: i64 = 100;

/// Who is asking, and about what: held while a query is put together.
pub struct QueryBuilder<'a> {
    pub catalog: &'a Catalog,
    pub ctx: &'a Ctx,
    pub about: Value,
    pub service: bool,
    pub params: Params,
    aliases: usize,
}

impl<'a> QueryBuilder<'a> {
    /// Starts with nothing asked yet.
    pub fn new(catalog: &'a Catalog, ctx: &'a Ctx) -> Self {
        Self {
            catalog,
            ctx,
            about: ctx.policy_context(),
            service: ctx.is_service(),
            params: Params::default(),
            aliases: 0,
        }
    }

    /// What the policy leaves of a table for this caller.
    pub fn allowed(&mut self, table: &Table, operation: Operation, alias: &str) -> Result<Where> {
        if self.service {
            return Ok(Where::All);
        }
        match table.rules.of(operation) {
            None => Ok(Where::None),
            Some(cond) => Ok(cond.to_sql(
                &self.about,
                &self.catalog.policies,
                table,
                alias,
                &mut self.params,
            )?),
        }
    }

    /// The answer when a policy leaves nothing at all.
    pub fn refused(&self) -> Error {
        if self.ctx.caller.is_none() {
            Error::unauthorized("Sign in to do that.").code("not_signed_in")
        } else {
            Error::forbidden("You may not do that.")
        }
    }

    /// One row of `alias` as JSON.
    pub fn row(
        &mut self,
        table: &Table,
        alias: &str,
        select: Option<&[String]>,
        expand: &[Expansion],
    ) -> Result<String> {
        let hidden = &table.settings.hidden;
        if select.is_none() && expand.is_empty() && (self.service || hidden.is_empty()) {
            return Ok(format!("row_to_json({alias})"));
        }
        let mut fields: Vec<String> = match select {
            None => table
                .columns
                .iter()
                .filter(|c| self.service || !hidden.contains(&c.name))
                .map(|c| format!("{alias}.{}", ident(&c.name)))
                .collect(),
            Some(names) => {
                let mut wanted: Vec<&str> = Vec::new();
                for name in table.primary_key.iter().chain(names) {
                    let c = visible_field(table, name, self.service)?;
                    if !wanted.contains(&c.name.as_str()) {
                        wanted.push(&c.name);
                    }
                }
                wanted
                    .iter()
                    .map(|n| format!("{alias}.{}", ident(n)))
                    .collect()
            }
        };
        for along in expand {
            fields.push(format!(
                "{} AS {}",
                self.along(table, alias, along)?,
                ident(&along.name)
            ));
        }
        self.aliases += 1;
        Ok(format!(
            "(SELECT row_to_json(x{0}) FROM (SELECT {1}) x{0})",
            self.aliases,
            fields.join(", ")
        ))
    }

    /// What a row points at (one, or null), or what points at it (a list). Each by its own
    /// table's policy.
    fn along(&mut self, table: &Table, alias: &str, along: &Expansion) -> Result<String> {
        let name = along.name.as_str();
        self.aliases += 1;
        let inner = format!("e{}", self.aliases);
        let to_one = table
            .links
            .iter()
            .find(|l| l.column == name || l.column.strip_suffix("_id") == Some(name))
            .or_else(|| table.links.iter().find(|l| l.table == name));
        if let Some(link) =
            to_one.filter(|l| self.service || !table.settings.hidden.contains(&l.column))
        {
            let target = self.catalog.table(&link.table)?;
            let Some(rule) = self.rule(target, Operation::Get, &inner)? else {
                return Ok("NULL::json".into());
            };
            let row = self.row(target, &inner, None, &along.inside)?;
            return Ok(format!(
                "(SELECT {row} FROM public.{} {inner} WHERE {inner}.{} = \
                 {alias}.{}{rule} LIMIT 1)",
                ident(&target.name),
                ident(&link.to),
                ident(&link.column)
            ));
        }
        // `comments`, or `comments!author_id` when more than one field points here
        let (other, by) = name
            .split_once('!')
            .map_or((name, None), |(t, c)| (t, Some(c)));
        let target = self.catalog.table(other).ok().and_then(|t| {
            Some((
                t,
                t.links
                    .iter()
                    .find(|l| l.table == table.name && by.is_none_or(|b| b == l.column))?,
            ))
        });
        let Some((target, link)) =
            target.filter(|(t, l)| self.service || !t.settings.hidden.contains(&l.column))
        else {
            return Err(Error::invalid(format!(
                "{} has nothing called \"{name}\" to expand.",
                table.name
            ))
            .code("unknown_relation"));
        };
        let Some(rule) = self.rule(target, Operation::List, &inner)? else {
            return Ok("'[]'::json".into());
        };
        let row = self.row(target, &inner, None, &along.inside)?;
        let order = target
            .primary_key
            .as_ref()
            .map(|k| format!(" ORDER BY {inner}.{}", ident(k)))
            .unwrap_or_default();
        Ok(format!(
            "(SELECT coalesce(json_agg(r{inner}.j), '[]'::json) FROM (SELECT \
             {row} AS j FROM public.{} {inner} WHERE {inner}.{} = \
             {alias}.{}{rule}{order} LIMIT {MOST_ALONG}) r{inner})",
            ident(&target.name),
            ident(&link.column),
            ident(&link.to)
        ))
    }

    /// A policy as ` AND ...`, or nothing when it leaves no rows.
    fn rule(&mut self, table: &Table, operation: Operation, alias: &str) -> Result<Option<String>> {
        // a table that says nothing about reading one row is read by the rule for reading many,
        // and the other way round
        let other = if operation == Operation::Get {
            Operation::List
        } else {
            Operation::Get
        };
        let operation = if table.settings.operations.contains_key(&operation) {
            operation
        } else {
            other
        };
        Ok(match self.allowed(table, operation, alias)? {
            Where::All => Some(String::new()),
            Where::None => None,
            Where::If(sql) => Some(format!(" AND {sql}")),
        })
    }
}
