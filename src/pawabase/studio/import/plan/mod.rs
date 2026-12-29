//! What a move will do, worked out before anything is changed.
//!
//! - `shape` reads the tables, `sql` writes them down again for this database.
//! - `rest` counts people and files, and says what is not moved.
//!
//! The plan is kept with the move: starting it later does what was shown.

mod rest;
mod shape;
mod sql;

pub use rest::there;

use ax1s_db::Db;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

use super::{rules::Found, source::Keys};
use crate::engine::Result;

/// A statement for this database.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Step {
    pub sql: String,
    /// What it is for, when it fails.
    pub about: String,
    /// Without it the rest is no use. The others are left out when they fail, and that is said.
    pub needed: bool,
    /// Asked first: not done when this is true.
    pub unless: Option<String>,
}

/// One table on its way.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Table {
    pub source: String,
    pub name: String,
    /// `keep`, or `new` when it was given an id because it had none of its own.
    pub keys: String,
    pub rows: i64,
    /// Where the rows are, by number: itself, or its partitions.
    pub parts: Vec<(i64, String)>,
    /// The columns that are copied.
    pub columns: Vec<String>,
    /// Columns that count by themselves.
    pub counted: Vec<String>,
    /// Without any key, a second run could not tell what is here already.
    pub once: bool,
    /// As `PATCH /rest/v1/manage/tables/{name}` takes them.
    pub settings: Value,
    pub rules: Map<String, Value>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Bucket {
    pub source: String,
    pub name: String,
    pub public: bool,
    pub files: i64,
    pub bytes: i64,
    /// As `POST /storage/v1/manage/buckets` takes it.
    pub settings: Value,
    /// How many of its rules are stricter than they were.
    pub locked: usize,
}

/// Something to know: `manual` to do, `review` to look at, `info`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Finding {
    pub level: String,
    pub area: String,
    pub subject: String,
    pub message: String,
    pub source: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Plan {
    pub tables: Vec<Table>,
    pub buckets: Vec<Bucket>,
    pub users: i64,
    /// Names of roles that rules ask for.
    pub roles: Vec<String>,
    pub findings: Vec<Finding>,
    /// Types and tables; and what waits until the rows are in.
    pub before: Vec<Step>,
    pub after: Vec<Step>,
    /// What stands in the way.
    pub errors: Vec<String>,
}

impl Plan {
    pub fn note(&mut self, level: &str, area: &str, subject: &str, message: impl Into<String>) {
        self.findings.push(Finding {
            level: level.into(),
            area: area.into(),
            subject: subject.into(),
            message: message.into(),
            source: None,
        });
    }

    /// Reads a project. Nothing changes there or here.
    pub async fn make(source: &Db, keys: &Keys) -> Result<Self> {
        let (mut plan, mut found) = (Self::default(), Found::default());
        let shapes = shape::read(source, &keys.schemas).await?;
        sql::write(&mut plan, shapes, &mut found);
        rest::files(source, &mut plan, &mut found).await?;
        rest::people(source, &mut plan).await?;
        rest::left(source, keys, &mut plan).await?;
        found.roles.sort();
        found.roles.dedup();
        plan.roles = found.roles;
        Ok(plan)
    }

    pub fn summary(&self) -> Value {
        let rules = self.tables.iter().flat_map(|table| table.rules.values());
        let locked = rules.clone().filter(|rule| rule["exact"] == false).count()
            + self.buckets.iter().map(|bucket| bucket.locked).sum::<usize>();
        json!({
            "tables": self.tables.len(),
            "rows": self.tables.iter().map(|table| table.rows).sum::<i64>(),
            "users": self.users,
            "buckets": self.buckets.len(),
            "files": self.buckets.iter().map(|bucket| bucket.files).sum::<i64>(),
            "rules": rules.count() + self.buckets.len() * 5,
            "rules_locked": locked,
        })
    }

    /// What is made here, to read.
    pub fn code(&self) -> Value {
        let steps = |steps: &[Step]| {
            steps.iter().map(|step| format!("{};\n", step.sql)).collect::<Vec<_>>().join("\n")
        };
        let pretty = |value: Map<String, Value>| {
            serde_json::to_string_pretty(&Value::Object(value)).unwrap_or_default()
        };
        let tables = self.tables.iter().map(|t| (t.name.clone(), t.settings.clone())).collect();
        let buckets = self.buckets.iter().map(|b| (b.name.clone(), b.settings.clone())).collect();
        json!({
            "tables.sql": steps(&self.before),
            "after-the-rows.sql": steps(&self.after),
            "rules.json": pretty(tables),
            "buckets.json": pretty(buckets),
        })
    }
}
