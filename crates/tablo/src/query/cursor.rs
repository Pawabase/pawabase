//! Cursors: the place of a page's last row, handed out and read again.
//!
//! A cursor holds the values of the row in every field that is sorted by, as text. It is not
//! signed: whoever makes one up only asks for other rows they may see anyway.

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use kernel::{
    Error, Result,
    catalog::Table,
    policy::{Kind, ident},
};

use crate::query::builder::QueryBuilder;

/// Rows after the one a cursor names. Nulls sort as Postgres sorts them: last going up, first
/// going down.
pub(crate) fn after_cursor(
    asking: &mut QueryBuilder,
    table: &Table,
    order: &[(String, bool)],
    cursor: &str,
) -> Result<String> {
    let bad =
        || Error::invalid("That cursor is not one of ours for this order.").code("invalid_cursor");
    let values: Vec<Option<String>> =
        serde_json::from_slice(&B64.decode(cursor).map_err(|_| bad())?).map_err(|_| bad())?;
    if values.len() != order.len() {
        return Err(bad());
    }
    let mut ways = Vec::new();
    let mut same: Vec<String> = Vec::new();
    for ((name, down), value) in order.iter().zip(values) {
        let c = table.column(name).ok_or_else(bad)?;
        let column = format!("t.{}", ident(name));
        let (beyond, equal) = match value {
            None => (
                down.then(|| format!("{column} IS NOT NULL")),
                format!("{column} IS NULL"),
            ),
            Some(text) => {
                let place = asking
                    .params
                    .text(Kind::of(&c.ty).parse(&text).ok_or_else(bad)?);
                let value = format!("({place})::{}", c.ty);
                (
                    Some(if *down {
                        format!("{column} < {value}")
                    } else if c.nullable {
                        format!("({column} > {value} OR {column} IS NULL)")
                    } else {
                        format!("{column} > {value}")
                    }),
                    format!("{column} = {value}"),
                )
            }
        };
        if let Some(beyond) = beyond {
            ways.push(
                same.iter()
                    .cloned()
                    .chain([beyond])
                    .collect::<Vec<_>>()
                    .join(" AND "),
            );
        }
        same.push(equal);
    }
    Ok(if ways.is_empty() {
        "false".into()
    } else {
        format!(
            "({})",
            ways.iter()
                .map(|w| format!("({w})"))
                .collect::<Vec<_>>()
                .join(" OR ")
        )
    })
}

/// The place of a row, as it is handed out.
pub fn encode_cursor(place: &str) -> String {
    B64.encode(place)
}
