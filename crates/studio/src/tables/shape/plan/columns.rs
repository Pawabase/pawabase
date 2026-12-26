//! Columns that come, go, or get another name, and what a table has beside its columns.

use kernel::catalog::Catalog;
use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::request::text;
use crate::tables::shape::complete::field;
use crate::tables::shape::links::{TOUCH, link_name, links, touch};
use crate::tables::shape::plan::Planner;
use crate::tables::shape::rules::{column_sql, default_sql, required, rule, rule_name};
use crate::tables::shape::types::{TIMES, stored};
use crate::tables::shape::{Change, fields};

impl Planner<'_> {
    /// New fields: each is a new column, or one that got another name. Gives back the names of the columns that go.
    ///
    /// Studio sends the whole definition, so a new name looks like one column gone and another come. When exactly one of the gone ones and exactly one of the
    /// new ones have a type, it is taken for the same column, and its values stay. `old` is given the new name too, so the later steps find it.
    pub fn add_and_rename(&mut self, old: &mut Value, new: &Value) -> Result<Vec<String>> {
        let mut gone: Vec<String> = fields(old)
            .iter()
            .map(|known| text(known, "name"))
            .filter(|name| field(new, name).is_none())
            .map(str::to_owned)
            .collect();
        let added: Vec<Value> = fields(new)
            .iter()
            .filter(|wanted| field(old, text(wanted, "name")).is_none())
            .cloned()
            .collect();
        for wanted in &added {
            let name = text(wanted, "name");
            let like = |other: &Value| {
                stored(other).ok() == stored(wanted).ok() && other["type"] == wanted["type"]
            };
            let alike: Vec<String> = gone
                .iter()
                .filter(|name| field(old, name).is_some_and(like))
                .cloned()
                .collect();
            let rivals = fields(new)
                .iter()
                .filter(|other| field(old, text(other, "name")).is_none() && like(other))
                .count();
            if let ([was], 1) = (alike.as_slice(), rivals) {
                gone.retain(|name| name != was);
                self.rename(old, was, name);
            } else {
                self.add(wanted, name)?;
            }
        }
        Ok(gone)
    }
    /// Adds a column. One that must have a value needs a default when there are rows.
    fn add(&mut self, wanted: &Value, name: &str) -> Result<()> {
        if required(wanted)
            && wanted.get("default").is_none_or(Value::is_null)
            && self.table.rows > 0
        {
            return Err(Error::invalid(format!(
                "{name} is required, but the rows there are have no value \
             for it. Give it a default, or make it optional."
            )));
        }
        let up = vec![format!("{} ADD COLUMN {}", self.alter, column_sql(wanted)?)];
        let down = vec![format!("{} DROP COLUMN {}", self.alter, ident(name))];
        self.steps.push(Change::new(
            "add_column",
            Some(name),
            format!("Add column {name}"),
            up,
            down,
        ));
        Ok(())
    }
    /// Gives a column another name, and its rule the name that goes with it.
    fn rename(&mut self, old: &mut Value, was: &str, name: &str) {
        let alter = &self.alter;
        let mut up = vec![format!(
            "{alter} RENAME COLUMN {} TO {}",
            ident(was),
            ident(name)
        )];
        let mut down = vec![format!(
            "{alter} RENAME COLUMN {} TO {}",
            ident(name),
            ident(was)
        )];
        let had_rule = rule(field(old, was).unwrap_or(&Value::Null)).is_some();
        let (rule_was, rule_now) = (rule_name(was), rule_name(name));
        if had_rule && rule_was != rule_now {
            up.push(format!(
                "{alter} RENAME CONSTRAINT {rule_was} TO {rule_now}"
            ));
            down.insert(
                0,
                format!("{alter} RENAME CONSTRAINT {rule_now} TO {rule_was}"),
            );
        }
        self.steps.push(Change::new(
            "rename_column",
            Some(name),
            format!("Rename {was} to {name}"),
            up,
            down,
        ));
        for (list, at) in [("fields", "name"), ("relations", "field")] {
            for entry in old[list].as_array_mut().into_iter().flatten() {
                if entry[at] == was {
                    entry[at] = json!(name);
                }
            }
        }
    }
    /// Removes columns. What was in each is put aside first, so undoing it brings back the values as well as the column.
    pub fn remove(&mut self, old: &Value, gone: &[String]) -> Result<()> {
        for name in gone {
            let known = field(old, name).cloned().unwrap_or_default();
            let (kept, copy) = self.park(name);
            let (alter, table, key, column) =
                (&self.alter, &self.table_sql, &self.key, ident(name));
            let up = vec![copy, format!("{alter} DROP COLUMN {column}")];
            let mut down = vec![
                format!("{alter} ADD COLUMN {column} {}", stored(&known)?),
                format!(
                    "UPDATE {table} SET {column} = k.value FROM {kept} k WHERE \
             k.id = {table}.{key}"
                ),
                format!("DROP TABLE {kept}"),
            ];
            // the rest of what it was comes back too
            if let Some(default) = default_sql(&known)? {
                down.push(format!(
                    "{alter} ALTER COLUMN {column} SET DEFAULT {default}"
                ));
            }
            if required(&known) {
                down.push(format!("{alter} ALTER COLUMN {column} SET NOT NULL"));
            }
            if known["unique"] == true {
                down.push(format!("{alter} ADD UNIQUE ({column})"));
            }
            if let Some(rule) = rule(&known) {
                down.push(self.add_rule(name, &rule));
            }
            let mut step = Change::new(
                "drop_column",
                Some(name),
                format!("Remove column {name} and what is in it"),
                up,
                down,
            );
            step.safe = false;
            step.parked = Some(kept);
            self.steps.push(step);
        }
        Ok(())
    }
    /// Columns that point at another table now, or point somewhere else, or no longer do.
    pub fn link(&mut self, catalog: &Catalog, old: &Value, new: &Value) {
        let alter = &self.alter;
        let (before, after) = (links(catalog, old), links(catalog, new));
        for link in after.iter().filter(|link| !before.contains(link)) {
            let (column, sql) = link;
            let make = format!("{alter} ADD CONSTRAINT {} {sql}", link_name(column));
            let drop = format!("{alter} DROP CONSTRAINT IF EXISTS {}", link_name(column));
            self.steps.push(Change::new(
                "change_column",
                Some(column),
                format!("Link {column}"),
                vec![drop.clone(), make],
                vec![drop],
            ));
        }
        // a column that is gone took its link with it
        for (column, sql) in before.iter().filter(|(column, _)| {
            field(new, column).is_some() && !after.iter().any(|link| link.0 == *column)
        }) {
            let up = vec![format!(
                "{alter} DROP CONSTRAINT IF EXISTS {}",
                link_name(column)
            )];
            let down = vec![format!(
                "{alter} ADD CONSTRAINT {} {sql}",
                link_name(column)
            )];
            self.steps.push(Change::new(
                "change_column",
                Some(column),
                format!("Unlink {column}"),
                up,
                down,
            ));
        }
    }
    /// Starts keeping when a row was made and changed. Turning that off changes nothing here: the columns are only no longer spoken of.
    pub fn timestamps(&mut self, old: &Value, new: &Value) {
        if new["timestamps"] != true || old["timestamps"] == true {
            return;
        }
        let missing: Vec<&str> = TIMES
            .into_iter()
            .filter(|name| self.table.column(name).is_none())
            .collect();
        if missing.is_empty() {
            return;
        }
        let alter = &self.alter;
        let mut up: Vec<String> = missing
            .iter()
            .map(|name| {
                format!("{alter} ADD COLUMN {name} timestamp with time zone NOT NULL DEFAULT now()")
            })
            .collect();
        up.push(touch(self.name));
        let mut down = vec![format!(
            "DROP TRIGGER IF EXISTS {TOUCH} ON {}",
            self.table_sql
        )];
        down.extend(
            missing
                .iter()
                .map(|name| format!("{alter} DROP COLUMN {name}")),
        );
        self.steps.push(Change::new(
            "add_column",
            Some("created_at"),
            "Keep when a row was made and changed".into(),
            up,
            down,
        ));
    }
}
