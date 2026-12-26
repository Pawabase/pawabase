//! What is done to a column that stays: another type, other rules, another default, required or not, unique or not.

use kernel::Result;
use kernel::policy::ident;
use serde_json::{Value, json};

use crate::request::text;
use crate::tables::shape::Change;
use crate::tables::shape::indexes::short;
use crate::tables::shape::plan::Planner;
use crate::tables::shape::rules::{default_sql, required, rule, rule_name};
use crate::tables::shape::types::{literal, stored};

impl Planner<'_> {
    /// Everything that is different about one field. Another type is a step of its own; the rest is one step together.
    pub fn change(&mut self, was: &Value, now: &Value) -> Result<()> {
        let name = text(now, "name");
        let column = ident(name);
        let (mut up, mut down, mut said) = (Vec::new(), Vec::new(), Vec::new());
        if stored(was)? != stored(now)? {
            self.retype(was, now)?;
        } else {
            self.other_rules(was, now, &mut up, &mut down, &mut said);
            let (default_was, default_now) = (default_sql(was)?, default_sql(now)?);
            if default_was != default_now {
                up.push(self.set_default(&column, default_now));
                down.push(self.set_default(&column, default_was));
                said.push("its default");
            }
        }
        let (alter, table) = (&self.alter, &self.table_sql);
        if required(was) != required(now) {
            // the rows without a value get the default first, or the column could not become required
            if required(now)
                && let Some(default) = default_sql(now)?
            {
                up.push(format!(
                    "UPDATE {table} SET {column} = {default} WHERE {column} IS NULL"
                ));
            }
            let set = |yes: bool| {
                format!(
                    "{alter} ALTER COLUMN {column} {} NOT NULL",
                    if yes { "SET" } else { "DROP" }
                )
            };
            up.push(set(required(now)));
            down.push(set(required(was)));
            said.push(if required(now) {
                "required now"
            } else {
                "optional now"
            });
        }
        if (was["unique"] == true) != (now["unique"] == true) {
            let (make, drop) = self.unique(name);
            if now["unique"] == true {
                up.push(make);
                down.push(drop);
                said.push("unique now");
            } else {
                up.push(drop);
                down.push(make);
                said.push("no longer unique");
            }
        }
        if !up.is_empty() {
            self.steps.push(Change::new(
                "change_column",
                Some(name),
                format!("Change {name}: {}", said.join(", ")),
                up,
                down,
            ));
        }
        Ok(())
    }
    /// Sets a column's default, or takes it away.
    fn set_default(&self, column: &str, default: Option<String>) -> String {
        match default {
            Some(default) => format!("{} ALTER COLUMN {column} SET DEFAULT {default}", self.alter),
            None => format!("{} ALTER COLUMN {column} DROP DEFAULT", self.alter),
        }
    }
    /// Puts the new rule in place of the old one, when they differ.
    fn other_rules(
        &self,
        was: &Value,
        now: &Value,
        up: &mut Vec<String>,
        down: &mut Vec<String>,
        said: &mut Vec<&str>,
    ) {
        let (rule_was, rule_now) = (rule(was), rule(now));
        if rule_was == rule_now {
            return;
        }
        let name = text(now, "name");
        let drop = format!(
            "{} DROP CONSTRAINT IF EXISTS {}",
            self.alter,
            rule_name(name)
        );
        if rule_was.is_some() {
            up.push(drop.clone());
        }
        if let Some(rule) = &rule_now {
            up.push(self.add_rule(name, rule));
        }
        down.push(drop);
        if let Some(rule) = &rule_was {
            down.push(self.add_rule(name, rule));
        }
        said.push("its rules");
    }
    /// The SQL that makes a column unique, and the SQL that ends that.
    ///
    /// A column made with `UNIQUE` has a constraint Postgres named, so the second looks for whatever constraint is on this column alone.
    fn unique(&self, name: &str) -> (String, String) {
        let (alter, table, column) = (&self.alter, &self.table_sql, ident(name));
        let index = ident(&short(&format!("ux_{}", self.name), name));
        let make = format!("{alter} ADD CONSTRAINT {index} UNIQUE ({column})");
        // the table's name is inside a format string inside a quoted one
        let inside = table.replace('%', "%%").replace('\'', "''");
        let drop = format!(
            "DO $pb$ DECLARE one text; BEGIN FOR one IN SELECT k.conname \
             FROM pg_constraint k JOIN pg_attribute x ON x.attrelid = k.conrelid AND k.conkey \
             = ARRAY[x.attnum] WHERE k.conrelid = {}::regclass AND k.contype = 'u' AND \
             x.attname = {} LOOP EXECUTE format('ALTER TABLE {inside} DROP CONSTRAINT %I', \
             one); END LOOP; END $pb$",
            literal(&json!(table)),
            literal(&json!(name))
        );
        (make, drop)
    }
    /// Gives a column another type, with its rule and its default taken off before and put on after: both are written for one type.
    ///
    /// A type that holds everything the old one did changes nothing. Any other may lose something, so the values are put aside first and the step has to be
    /// confirmed; undoing it empties the column, gives it its old type, and puts the values back.
    fn retype(&mut self, was: &Value, now: &Value) -> Result<()> {
        let name = text(now, "name");
        let (type_was, type_now) = (stored(was)?, stored(now)?);
        let (rule_was, rule_now) = (rule(was), rule(now));
        let wider = is_wider(&type_was, &type_now);
        let (kept, copy) = self.park(name);
        let (alter, table, key, column) = (&self.alter, &self.table_sql, &self.key, ident(name));
        let drop_rule = format!("{alter} DROP CONSTRAINT IF EXISTS {}", rule_name(name));
        let drop_default = self.set_default(&column, None);

        let mut up = Vec::new();
        if rule_was.is_some() {
            up.push(drop_rule.clone());
        }
        if !wider {
            up.push(copy);
        }
        up.push(drop_default.clone());
        let cast = if type_now == "jsonb" && !type_was.starts_with("json") {
            format!("to_jsonb({column})")
        } else if type_was == "jsonb" {
            // the value itself, not the JSON of it: a text without its quotes
            format!("({column} #>> '{{}}')::{type_now}")
        } else {
            format!("{column}::text::{type_now}")
        };
        up.push(format!(
            "{alter} ALTER COLUMN {column} TYPE {type_now} USING {cast}"
        ));
        if let Some(default) = default_sql(now)? {
            up.push(self.set_default(&column, Some(default)));
        }
        if let Some(rule) = &rule_now {
            up.push(self.add_rule(name, rule));
        }

        let mut down = vec![drop_rule, drop_default];
        if wider {
            down.push(format!(
                "{alter} ALTER COLUMN {column} TYPE {type_was} USING \
             {column}::text::{type_was}"
            ));
        } else {
            down.push(format!("{alter} ALTER COLUMN {column} DROP NOT NULL"));
            down.push(format!(
                "{alter} ALTER COLUMN {column} TYPE {type_was} USING NULL"
            ));
            down.push(format!(
                "UPDATE {table} SET {column} = k.value FROM {kept} k WHERE \
             k.id = {table}.{key}"
            ));
            down.push(format!("DROP TABLE {kept}"));
            if required(was) {
                down.push(format!("{alter} ALTER COLUMN {column} SET NOT NULL"));
            }
        }
        if let Some(default) = default_sql(was)? {
            down.push(self.set_default(&column, Some(default)));
        }
        if let Some(rule) = &rule_was {
            down.push(self.add_rule(name, rule));
        }

        let kind = |field: &Value| field["type"].as_str().unwrap_or("string").to_owned();
        let detail = if was["type"] == now["type"] {
            format!("Change the size of {name}")
        } else {
            format!(
                "Change the type of {name} from {} to {}",
                kind(was),
                kind(now)
            )
        };
        let mut step = Change::new("retype_column", Some(name), detail, up, down);
        step.safe = wider;
        step.parked = (!wider).then_some(kept);
        self.steps.push(step);
        Ok(())
    }
}

/// Whether every value of one type fits the other: a text that may be longer now, or as long as it likes.
fn is_wider(was: &str, now: &str) -> bool {
    let size = |kind: &str| {
        kind.strip_prefix("character varying(")
            .map(|rest| rest.trim_end_matches(')').parse::<i64>().ok())
    };
    matches!((size(was), size(now)), (Some(was), Some(now)) if was <= now)
        || was.starts_with("character varying") && now == "text"
}
