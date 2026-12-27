//! Values that travel beside a query.
//!
//! Nothing that came with a request is ever written into SQL: its place is (`$3::text`), and the
//! value goes along. Everything travels as text and the query says what it is, so one prepared
//! statement serves every value.

use ax1s_db::{Sql, ToValue, Value};

/// A value sent beside a query, never inside it.
#[derive(Clone, Debug, PartialEq)]
pub enum Param {
    Text(Option<String>),
    List(Vec<String>),
}

impl ToValue for Param {
    fn to_value(&self) -> Value {
        match self {
            Self::Text(value) => value.to_value(),
            Self::List(values) => values.to_value(),
        }
    }
}

/// The values of one query, in the order of their places.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Params(pub Vec<Param>);

impl Params {
    /// Adds a value and gives back its place: `$3::text`.
    pub fn text(&mut self, value: impl Into<String>) -> String {
        self.maybe(Some(value.into()))
    }

    /// The same for a value that may be null.
    pub fn maybe(&mut self, value: Option<String>) -> String {
        self.0.push(Param::Text(value));
        format!("${}::text", self.0.len())
    }

    /// The same for a list: `$3::text[]`.
    pub fn list(&mut self, values: Vec<String>) -> String {
        self.0.push(Param::List(values));
        format!("${}::text[]", self.0.len())
    }

    /// The query these values belong to.
    pub fn query(&self, text: &str) -> Sql {
        let values: Vec<_> = self.0.iter().map(|value| value as &(dyn ToValue + Sync)).collect();
        Sql::numbered(text, &values)
    }
}

/// A name as SQL writes it. Every name of a table or field goes through here.
pub fn ident(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}
