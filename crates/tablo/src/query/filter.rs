//! One filter as SQL.
//!
//! A value is read as the type of its field first. What the field could not hold is refused
//! here, in words, and not by Postgres.

use kernel::{
    Error, Result,
    catalog::{Column, Table},
    policy::{Kind, Params, ident},
};
use serde_json::json;

use crate::query::address::FilterOperator;

/// A field someone may see, or a sentence saying there is none by that name: a hidden one is
/// not told apart.
pub fn visible_field<'a>(table: &'a Table, name: &str, service: bool) -> Result<&'a Column> {
    table
        .column(name)
        .filter(|_| service || !table.settings.hidden.iter().any(|h| h == name))
        .ok_or_else(|| {
            Error::invalid(format!("{} has no field called \"{name}\".", table.name))
                .code("unknown_field")
        })
}

/// One filter as SQL about the row `alias`.
pub fn filter_sql(
    table: &Table,
    alias: &str,
    (name, op, value): &(String, FilterOperator, String),
    service: bool,
    params: &mut Params,
) -> Result<String> {
    let bad = || {
        Error::invalid(format!("\"{value}\" is not something \"{name}\" could be."))
            .code("invalid_filter")
    };
    let (column, ty) = match name.split_once('.') {
        None => {
            let c = visible_field(table, name, service)?;
            (format!("{alias}.{}", ident(&c.name)), c.ty.clone())
        }
        // inside a JSON field, compared as text
        Some((outer, inner)) => {
            let c = visible_field(table, outer, service)?;
            if Kind::of(&c.ty) != Kind::Json {
                return Err(Error::invalid(format!(
                    "\"{outer}\" has nothing inside it."
                )));
            }
            let path = params.list(inner.split('.').map(str::to_owned).collect());
            (
                format!("({alias}.{} #>> {path})", ident(&c.name)),
                "text".to_owned(),
            )
        }
    };
    let kind = Kind::of(&ty);
    let one = |params: &mut Params, text: &str| -> Result<String> {
        let place = params.text(kind.parse(text).ok_or_else(bad)?);
        Ok(if ty == "text" {
            place
        } else {
            format!("({place})::{ty}")
        })
    };
    Ok(match op {
        FilterOperator::Eq if value == "null" && kind != Kind::Text => format!("{column} IS NULL"),
        FilterOperator::Eq
        | FilterOperator::Neq
        | FilterOperator::Gt
        | FilterOperator::Gte
        | FilterOperator::Lt
        | FilterOperator::Lte => {
            let sign = match op {
                FilterOperator::Eq => "=",
                FilterOperator::Neq => "<>",
                FilterOperator::Gt => ">",
                FilterOperator::Gte => ">=",
                FilterOperator::Lt => "<",
                _ => "<=",
            };
            format!("{column} {sign} {}", one(params, value)?)
        }
        FilterOperator::Like | FilterOperator::Ilike => {
            let place = params.text(value.replace('*', "%"));
            format!(
                "{column}::text {} {place}",
                if *op == FilterOperator::Like {
                    "LIKE"
                } else {
                    "ILIKE"
                }
            )
        }
        FilterOperator::In | FilterOperator::Nin => {
            let list: Vec<String> = value
                .trim_start_matches('(')
                .trim_end_matches(')')
                .split(',')
                .filter(|v| !v.is_empty())
                .map(|v| kind.parse(v.trim()).ok_or_else(bad))
                .collect::<Result<_>>()?;
            if list.len() > 500 {
                return Err(Error::invalid(
                    "A list in a filter holds at most 500 values.",
                ));
            }
            let place = params.list(list);
            if *op == FilterOperator::In {
                format!("{column} = ANY(({place})::{ty}[])")
            } else {
                format!("{column} <> ALL(({place})::{ty}[])")
            }
        }
        FilterOperator::Is | FilterOperator::IsNot => {
            let what = match value.as_str() {
                "null" => "NULL",
                "true" if kind == Kind::Bool => "TRUE",
                "false" if kind == Kind::Bool => "FALSE",
                _ => return Err(bad()),
            };
            format!(
                "{column} IS {}{what}",
                if *op == FilterOperator::Is {
                    ""
                } else {
                    "NOT "
                }
            )
        }
        FilterOperator::Has => match &kind {
            Kind::List(inner) => {
                let place = params.text(inner.parse(value).ok_or_else(bad)?);
                format!("{column} @> ARRAY[{place}]::{ty}")
            }
            Kind::Json => {
                let place = params.text(json!([value]).to_string());
                format!("{column} @> ({place})::jsonb")
            }
            _ => return Err(Error::invalid(format!("\"{name}\" is not a list."))),
        },
    })
}
