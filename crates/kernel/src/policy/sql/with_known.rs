//! A field on the left and something known on the right: `$record.status` and `"open"`.

use serde_json::Value;

use super::{Compiler, Field, Where};
use crate::policy::{
    Kind, Op, PolicyError,
    values::{json_forms, moment, plain},
    wrong,
};

/// What a text in the database must look like to have an order with a time.
const LOOKS_LIKE_A_DAY: &str = "'^\\d{4}-\\d\\d-\\d\\d'";

impl Compiler<'_> {
    pub(super) fn field_with_known(
        &mut self,
        op: Op,
        field: &Field,
        value: &Value,
        written_null: bool,
    ) -> Result<Where, PolicyError> {
        if matches!(op, Op::Eq | Op::Ne) && matches!(field.kind, Kind::List(_)) && !value.is_null()
        {
            return wrong(format!("{} is a list; use \"contains\"", field.sql));
        }
        Ok(match op {
            // Something missing about the caller finds nothing; a null in the policy finds nulls.
            Op::Eq if value.is_null() && written_null => Where::If(field.is_null()),
            Op::Eq if value.is_null() => Where::None,
            Op::Eq => self.equals(field, value).map_or(Where::None, Where::If),
            Op::Ne if value.is_null() => Where::If(format!("NOT ({})", field.is_null())),
            Op::Ne => match self.equals(field, value) {
                Some(text) => Where::If(format!("({text}) IS NOT TRUE")),
                None => Where::All,
            },
            Op::Gt => self.ordered(">", field, value)?,
            Op::Gte => self.ordered(">=", field, value)?,
            Op::Lt => self.ordered("<", field, value)?,
            Op::Lte => self.ordered("<=", field, value)?,
            Op::In => self.one_of(field, value, written_null),
            Op::Contains => self.contains(field, value)?,
            Op::StartsWith | Op::EndsWith => match plain(value) {
                None => Where::None,
                Some(part) => {
                    let place = self.params.text(part);
                    let whole = field.text()?;
                    Where::If(if op == Op::StartsWith {
                        format!("starts_with({whole}, {place})")
                    } else {
                        format!("right({whole}, length({place})) = {place}")
                    })
                }
            },
            Op::Matches => match value.as_str() {
                None => Where::None,
                Some(pattern) => {
                    let place = self.params.text(pattern);
                    Where::If(format!("{} ~ {place}", field.text()?))
                }
            },
            Op::Grants => return wrong("what is held must come from $auth"),
        })
    }

    /// The place of a value, as the field's own type: an index on the field can then be used.
    fn cast(&mut self, field: &Field, text: String) -> String {
        let place = self.params.text(text);
        if field.kind == Kind::Text && field.ty == "text" {
            place
        } else {
            format!("({place})::{}", field.ty)
        }
    }

    /// Equality with one value, or nothing when the field could never hold it. A number and its
    /// text are the same thing: ids are numbers in a table and text in a token.
    fn equals(&mut self, field: &Field, value: &Value) -> Option<String> {
        if field.kind == Kind::Json {
            let mut places: Vec<String> = json_forms(value)
                .into_iter()
                .map(|form| format!("{} = ({})::jsonb", field.sql, self.params.text(form)))
                .collect();
            return Some(if places.len() == 1 {
                places.remove(0)
            } else {
                format!("({})", places.join(" OR "))
            });
        }
        if field.kind == Kind::Other {
            return value
                .as_str()
                .map(|text| format!("{}::text = {}", field.sql, self.params.text(text)));
        }
        let text = field.kind.write(value, false)?;
        let cast = self.cast(field, text);
        Some(format!("{} = {cast}", field.sql))
    }

    fn ordered(&mut self, sign: &str, field: &Field, value: &Value) -> Result<Where, PolicyError> {
        if value.is_null() {
            return Ok(Where::None);
        }
        let sql = &field.sql;
        if matches!(
            field.kind,
            Kind::Bool | Kind::Uuid | Kind::List(_) | Kind::Other
        ) {
            return wrong(format!("{sql} has no order"));
        }
        if field.kind == Kind::Json {
            return Ok(self.ordered_json(sign, sql, value));
        }
        let Some(text) = field.kind.write(value, true) else {
            // A whole number still has an order with 2.5.
            if field.kind == Kind::Int && value.is_number() {
                let place = self.params.text(value.to_string());
                return Ok(Where::If(format!("{sql} {sign} ({place})::numeric")));
            }
            return Ok(Where::None);
        };
        let cast = self.cast(field, text);
        let is_time = value.as_str().and_then(moment).is_some();
        // COLLATE "C" compares letter by letter, as we do: Postgres would follow the database's
        // language.
        Ok(Where::If(match field.kind {
            Kind::Text if is_time => {
                format!("({sql} ~ {LOOKS_LIKE_A_DAY} AND {sql} COLLATE \"C\" {sign} {cast})")
            }
            Kind::Text => format!("{sql} COLLATE \"C\" {sign} {cast}"),
            _ => format!("{sql} {sign} {cast}"),
        }))
    }

    /// CASE and not AND: Postgres may look at both sides of an AND, and the cast of what is no
    /// number would fail the whole query.
    fn ordered_json(&mut self, sign: &str, sql: &str, value: &Value) -> Where {
        match value {
            Value::Number(number) => {
                let place = self.params.text(number.to_string());
                Where::If(format!(
                    "CASE WHEN jsonb_typeof({sql}) = 'number' \
                    THEN ({sql})::numeric {sign} ({place})::numeric ELSE false END"
                ))
            }
            // A time in JSON is only text; what is not a time has no order with one.
            Value::String(text) => {
                let place = self.params.text(text.clone());
                let dated = if moment(text).is_some() {
                    format!(" AND ({sql} #>> '{{}}') ~ {LOOKS_LIKE_A_DAY}")
                } else {
                    String::new()
                };
                Where::If(format!(
                    "CASE WHEN jsonb_typeof({sql}) = 'string'{dated} \
                    THEN ({sql} #>> '{{}}') COLLATE \"C\" {sign} {place} ELSE false END"
                ))
            }
            _ => Where::None,
        }
    }

    /// The field's value is one of a known list.
    fn one_of(&mut self, field: &Field, value: &Value, written_null: bool) -> Where {
        let Value::Array(list) = value else {
            return Where::None;
        };
        let mut parts = Vec::new();
        if matches!(field.kind, Kind::Json | Kind::Other) {
            for value in list.iter().filter(|value| !value.is_null()) {
                parts.extend(self.equals(field, value));
            }
        } else {
            let texts: Vec<String> = list
                .iter()
                .filter_map(|value| field.kind.write(value, false))
                .collect();
            if !texts.is_empty() {
                let place = self.params.list(texts);
                parts.push(format!("{} = ANY(({place})::{}[])", field.sql, field.ty));
            }
        }
        if written_null {
            parts.push(field.is_null());
        }
        match parts.len() {
            0 => Where::None,
            1 => Where::If(parts.remove(0)),
            _ => Where::If(format!("({})", parts.join(" OR "))),
        }
    }

    /// The field, a list or a text, has a known value in it.
    fn contains(&mut self, field: &Field, value: &Value) -> Result<Where, PolicyError> {
        if value.is_null() {
            return Ok(Where::None);
        }
        Ok(match &field.kind {
            Kind::List(inner) => match inner.write(value, false) {
                None => Where::None,
                Some(text) => {
                    let place = self.params.text(text);
                    Where::If(format!(
                        "({place})::{} = ANY({})",
                        field.ty.trim_end_matches("[]"),
                        field.sql
                    ))
                }
            },
            // It may hold either, which only the row knows.
            Kind::Json => {
                let mut parts = self.json_list_has(field, value);
                if let Some(part) = plain(value) {
                    let place = self.params.text(part);
                    parts.push(format!("strpos({}, {place}) > 0", field.text()?));
                }
                Where::If(format!("({})", parts.join(" OR ")))
            }
            _ => match plain(value) {
                None => Where::None,
                Some(part) => {
                    let place = self.params.text(part);
                    Where::If(format!("strpos({}, {place}) > 0", field.text()?))
                }
            },
        })
    }

    /// One condition for each way the value may stand in a list in JSON.
    pub(super) fn json_list_has(&mut self, field: &Field, value: &Value) -> Vec<String> {
        json_forms(value)
            .into_iter()
            .map(|form| {
                let place = self.params.text(format!("[{form}]"));
                format!(
                    "(jsonb_typeof({0}) = 'array' AND {0} @> ({place})::jsonb)",
                    field.sql
                )
            })
            .collect()
    }
}
