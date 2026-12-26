//! From a table as it is to a table as it is wanted.
//!
//! The steps come in the order they have to run in: columns that got another name, new columns, columns that go, changes of columns, links between tables,
//! timestamps, and indexes last. `columns` has the first three and `changes` what is done to a column that stays.

use kernel::catalog::{Catalog, Table};
use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::Value;

use crate::request::text;
use crate::tables::shape::complete::field;
use crate::tables::shape::rules::rule_name;
use crate::tables::shape::{Change, fields, indexes, table_name};

mod changes;
mod columns;

/// What every step of one plan needs to know.
pub struct Planner<'a> {
    /// The table as the database has it.
    pub table: &'a Table,
    pub name: &'a str,
    /// The same with its schema, quoted.
    pub table_sql: String,
    /// `ALTER TABLE …`, which most steps begin with.
    pub alter: String,
    /// The column of the table's id, quoted.
    pub key: String,
    /// What is put aside by this plan has names that begin with this.
    pub tag: &'a str,
    /// How many columns were put aside so far.
    pub parks: usize,
    pub steps: Vec<Change>,
}
impl Planner<'_> {
    /// Puts a column's values aside, with the id of each row: the table they go in, and the SQL that puts them there.
    pub fn park(&mut self, column: &str) -> (String, String) {
        self.parks += 1;
        let kept = format!("parked.{}", ident(&format!("{}_{}", self.tag, self.parks)));
        let column = ident(column);
        let copy = format!(
            "CREATE TABLE {kept} AS SELECT {} AS id, {column} AS value \
             FROM {} WHERE {column} IS NOT NULL",
            self.key, self.table_sql
        );
        (kept, copy)
    }
    /// Gives a column the rule of its field. Rows there are already are not looked at: a rule is for what is written from now on.
    pub fn add_rule(&self, column: &str, rule: &str) -> String {
        format!(
            "{} ADD CONSTRAINT {} CHECK ({rule}) NOT VALID",
            self.alter,
            rule_name(column)
        )
    }
}

/// What makes a table that is `old` into `new`. `tag` names what is put aside.
pub fn plan(
    catalog: &Catalog,
    table: &Table,
    old: &Value,
    new: &Value,
    tag: &str,
) -> Result<Vec<Change>> {
    if old["primary_key"] != new["primary_key"] || old["id_type"] != new["id_type"] {
        return Err(Error::invalid("A table keeps the id it was made with."));
    }
    let name = text(new, "name");
    let table_sql = table_name(name);
    let alter = format!("ALTER TABLE {table_sql}");
    let key = ident(text(old, "primary_key"));
    let mut planner = Planner {
        table,
        name,
        table_sql,
        alter,
        key,
        tag,
        parks: 0,
        steps: Vec::new(),
    };
    // from here on `old` has the names the columns have after the first steps
    let mut old = old.clone();
    let gone = planner.add_and_rename(&mut old, new)?;
    planner.remove(&old, &gone)?;
    for field_now in fields(new) {
        if let Some(field_was) = field(&old, text(field_now, "name")) {
            planner.change(field_was, field_now)?;
        }
    }
    planner.link(catalog, &old, new);
    planner.timestamps(&old, new);
    let mut steps = planner.steps;
    steps.extend(indexes::indexes(Some(&old), new)?);
    Ok(steps)
}
