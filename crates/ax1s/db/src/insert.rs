//! Many rows in one trip.

use crate::{Engine, Error, Result, Sql, Value};

/// What can be put in a table: `#[derive(Insert)]` on a struct.
///
/// ```
/// use ax1s_db::Insert;
///
/// #[derive(Insert)]
/// struct NewUser {
///     name: String,
///     email: Option<String>,
/// }
/// ```
pub trait Insert {
    /// The names of the columns.
    const COLUMNS: &'static [&'static str];

    /// The values, in the same order.
    fn values(&self) -> Vec<Value>;
}

impl<T: Insert> Insert for &T {
    const COLUMNS: &'static [&'static str] = T::COLUMNS;

    fn values(&self) -> Vec<Value> {
        (*self).values()
    }
}

/// The most values one statement may have.
const fn most(engine: Engine) -> usize {
    match engine {
        Engine::Postgres | Engine::MySql => 60_000,
        Engine::Sqlite => 32_000,
    }
}

/// One statement for as many rows as fit in it.
pub(crate) fn statements<T: Insert>(table: &str, rows: &[T], engine: Engine) -> Result<Vec<Sql>> {
    let mut head = String::from("insert into ");
    for (i, part) in table.split('.').enumerate() {
        if i > 0 {
            head.push('.');
        }
        head.push_str(&quoted(part, engine)?);
    }
    head.push_str(" (");
    for (i, column) in T::COLUMNS.iter().enumerate() {
        if i > 0 {
            head.push_str(", ");
        }
        head.push_str(&quoted(column, engine)?);
    }
    head.push_str(") values ");

    let at_once = (most(engine) / T::COLUMNS.len().max(1)).max(1);
    Ok(rows
        .chunks(at_once)
        .map(|rows| {
            let mut sql = Sql::raw(head.clone());
            for (i, row) in rows.iter().enumerate() {
                sql.text(if i > 0 { ", (" } else { "(" });
                sql.bind(crate::list(row.values()));
                sql.text(")");
            }
            sql
        })
        .collect())
}

fn quoted(name: &str, engine: Engine) -> Result<String> {
    if name.is_empty() || name.contains(['"', '`', '\0']) {
        return Err(Error::internal(format!("{name:?} cannot be the name of a table or column.")));
    }
    Ok(match engine {
        Engine::MySql => format!("`{name}`"),
        Engine::Postgres | Engine::Sqlite => format!("\"{name}\""),
    })
}
