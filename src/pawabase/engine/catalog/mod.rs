//! What tables there are, what of them the API serves, and the policies: read once, held in
//! memory, read again when something changes.
//!
//! The tables are the project's own, made with Studio or any other way, so what is true about
//! them is asked of Postgres (`load`). What we add to a table, such as its policies, is in
//! `pb.tables` (`settings`), which is kept with the tables as they change (`follow`).

mod follow;
mod load;
mod rename;
mod settings;

use std::collections::HashMap;

use serde::Serialize;

use crate::engine::{
    Error,
    policy::{Fields, Policies},
};

pub use follow::{follow, mark};
pub use load::decidable;
pub use rename::{Renames, rename_in_policy};
pub use settings::{Operation, Rule, Rules, TableSettings};

#[derive(Default)]
pub struct Catalog {
    /// Every table of the project, also those the API does not serve.
    pub tables: HashMap<String, Table>,
    pub policies: Policies,
}

impl Catalog {
    /// A table the API serves. One it does not is told of as if it were not there.
    pub fn table(&self, name: &str) -> crate::engine::Result<&Table> {
        self.tables
            .get(name)
            .filter(|table| table.exposed)
            .ok_or_else(|| Error::not_found(format!("There is no table called \"{name}\".")))
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct Table {
    pub name: String,
    /// Postgres's own number for it, which stays when it is renamed.
    #[serde(skip)]
    pub oid: u32,
    pub columns: Vec<Column>,
    /// Only when it is a single column.
    pub primary_key: Option<String>,
    pub links: Vec<Link>,
    /// About how many rows, as Postgres last counted.
    pub rows: i64,
    pub bytes: i64,
    /// Whether the API serves it.
    pub exposed: bool,
    pub settings: TableSettings,
    /// The operations whose policy cannot be decided, for example because a field it looks at is
    /// gone. They let nobody in without a secret key.
    pub problems: Vec<Problem>,
    /// The settings' policies, read. Asked for every request, so not read each time.
    #[serde(skip)]
    pub rules: Rules,
}

/// Why a policy lets nobody in.
#[derive(Clone, Debug, Serialize)]
pub struct Problem {
    pub operation: Operation,
    pub message: String,
}

impl Table {
    pub fn column(&self, name: &str) -> Option<&Column> {
        self.columns.iter().find(|column| column.name == name)
    }
}

impl Fields for Table {
    fn type_of(&self, field: &str) -> Option<&str> {
        self.column(field).map(|column| column.ty.as_str())
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct Column {
    pub name: String,
    /// As Postgres writes it: `character varying(80)`.
    #[serde(rename = "type")]
    pub ty: String,
    pub nullable: bool,
    /// The SQL of its default.
    pub default: Option<String>,
    /// Postgres fills it itself, and nobody else may.
    pub generated: bool,
    /// No two rows have the same, by itself.
    pub unique: bool,
    pub comment: Option<String>,
}

/// `column` points at `table.to`.
#[derive(Clone, Debug, Serialize)]
pub struct Link {
    pub column: String,
    pub table: String,
    pub to: String,
}
