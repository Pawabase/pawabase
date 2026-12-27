//! A field of the row as SQL, and what can be asked about it by itself.

use crate::engine::policy::{Kind, PolicyError, wrong};

/// A field of the row, or something inside a JSON field.
pub(super) struct Field {
    pub sql: String,
    pub kind: Kind,
    /// Its type as Postgres writes it.
    pub ty: String,
}

impl Field {
    /// The field as text, for conditions about text. A time, a list or a yes/no is written
    /// differently in different places, so those are refused.
    pub fn text(&self) -> Result<String, PolicyError> {
        Ok(match self.kind {
            Kind::Text => self.sql.clone(),
            Kind::Json => format!(
                "(CASE WHEN jsonb_typeof({0}) IN ('string', 'number') THEN {0} #>> '{{}}' END)",
                self.sql
            ),
            Kind::Int | Kind::Number | Kind::Uuid | Kind::Other => format!("{}::text", self.sql),
            _ => {
                return wrong(format!(
                    "{} is not text, and this condition is about text",
                    self.sql
                ));
            }
        })
    }

    /// Whether it holds nothing. In a JSON field `null` is a value of its own that means the same.
    pub fn is_null(&self) -> String {
        if self.kind == Kind::Json {
            format!("({0} IS NULL OR {0} = 'null'::jsonb)", self.sql)
        } else {
            format!("{} IS NULL", self.sql)
        }
    }

    /// Whether it holds something, or with `not` whether it holds nothing.
    pub fn exists(&self, not: bool) -> String {
        match (&self.kind, not) {
            (Kind::Json, false) => format!("({0} IS NOT NULL AND {0} <> 'null'::jsonb)", self.sql),
            (_, false) => format!("{} IS NOT NULL", self.sql),
            (_, true) => self.is_null(),
        }
    }

    /// As `values::truthy`, for this field.
    pub fn truthy(&self) -> String {
        match self.kind {
            Kind::Bool => self.sql.clone(),
            Kind::Int | Kind::Number => format!("{} <> 0", self.sql),
            Kind::Text => format!("{} <> ''", self.sql),
            Kind::List(_) => format!("cardinality({}) > 0", self.sql),
            Kind::Json => format!(
                "{} NOT IN ('null'::jsonb, 'false'::jsonb, '0'::jsonb, '\"\"'::jsonb, '[]'::jsonb, \
            '{{}}'::jsonb)",
                self.sql
            ),
            _ => format!("{} IS NOT NULL", self.sql),
        }
    }
}
