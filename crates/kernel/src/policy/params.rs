//! Values that travel beside a query.
//!
//! Nothing that came with a request is ever written into SQL: its place is (`$3::text`), and the
//! value goes along. Everything travels as text and the query says what it is, so one prepared
//! statement serves every value.

use std::error::Error;

use bytes::BytesMut;
use tokio_postgres::types::{IsNull, ToSql, Type, to_sql_checked};

/// A value sent beside a query, never inside it.
#[derive(Clone, Debug, PartialEq)]
pub enum Param {
    Text(Option<String>),
    List(Vec<String>),
}

impl ToSql for Param {
    fn to_sql(
        &self,
        ty: &Type,
        out: &mut BytesMut,
    ) -> Result<IsNull, Box<dyn Error + Sync + Send>> {
        match self {
            Self::Text(value) => value.to_sql(ty, out),
            Self::List(values) => values.to_sql(ty, out),
        }
    }

    fn accepts(ty: &Type) -> bool {
        matches!(*ty, Type::TEXT | Type::TEXT_ARRAY)
    }

    to_sql_checked!();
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

    /// As `tokio_postgres` takes them.
    pub fn refs(&self) -> Vec<&(dyn ToSql + Sync)> {
        self.0
            .iter()
            .map(|param| param as &(dyn ToSql + Sync))
            .collect()
    }
}

/// A name as SQL writes it. Every name of a table or field goes through here.
pub fn ident(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}
