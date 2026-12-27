//! Lists of jobs as one JSON value, which each database reads as rows.

use ax1s_db::Engine;

#[derive(Clone, Copy)]
pub enum Column {
    Number,
    Word,
    Text,
}
use Column::{Number, Text, Word};

pub const IDS: &[(&str, Column)] = &[("id", Word)];
pub const CLAIMS: &[(&str, Column)] = &[("id", Word), ("turn", Number)];
pub const ENDS: &[(&str, Column)] = &[
    ("id", Word),
    ("turn", Number),
    ("goes", Number),
    ("wait", Number),
    ("back", Number),
    ("why", Text),
];
pub const NEW: &[(&str, Column)] = &[
    ("id", Word),
    ("queue", Word),
    ("name", Word),
    ("place", Number),
    ("tries", Number),
    ("timeout", Number),
    ("unique_key", Word),
    ("payload", Text),
    ("wait", Number),
    ("start", Number),
];

/// A JSON value as rows called `j`.
pub fn rows(engine: Engine, columns: &[(&str, Column)]) -> String {
    let each = |write: &dyn Fn(&str, Column) -> String| {
        columns.iter().map(|(name, kind)| write(name, *kind)).collect::<Vec<_>>().join(", ")
    };
    match engine {
        Engine::Postgres => {
            let columns = each(&|name, kind| match kind {
                Number => format!("{name} bigint"),
                Word | Text => format!("{name} text"),
            });
            format!("json_to_recordset({{}}::json) as j({columns})")
        }
        Engine::MySql => {
            const BINARY: &str = "character set utf8mb4 collate utf8mb4_0900_bin";
            let columns = each(&|name, kind| match kind {
                Number => format!("{name} bigint path '$.{name}'"),
                Word => format!("{name} varchar(512) {BINARY} path '$.{name}'"),
                Text => format!("{name} longtext {BINARY} path '$.{name}'"),
            });
            format!("json_table({{}}, '$[*]' columns({columns})) as j")
        }
        _ => {
            let columns = each(&|name, _| format!("value ->> '{name}' as {name}"));
            format!("(select {columns} from json_each({{}})) as j")
        }
    }
}
