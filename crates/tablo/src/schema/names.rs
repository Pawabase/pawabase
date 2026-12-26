//! Which names tables, fields and indexes can have, and finding a table by its name.

use kernel::{
    Error, Result,
    catalog::{Catalog, Table},
};

/// A name for a table, field or index.
pub(crate) fn check_name(text: &str) -> Result<&str> {
    let fits = text.len() <= 63
        && text.starts_with(|c: char| c.is_ascii_lowercase() || c == '_')
        && text
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
    if fits {
        Ok(text)
    } else {
        Err(Error::invalid(format!(
            "\"{text}\" cannot be a name: use small letters, digits and _, \
             and start with a letter."
        )))
    }
}

/// A table by its name, also one that is not in the API.
pub(crate) fn find_table<'a>(app: &'a Catalog, table: &str) -> Result<&'a Table> {
    app.tables
        .get(table)
        .ok_or_else(|| Error::not_found(format!("There is no table called \"{table}\".")))
}
