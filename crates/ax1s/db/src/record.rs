//! A row as it comes from the database, and what it can become.

use crate::{Error, FromValue, Result, Value};
use std::sync::Arc;

/// One row: the names of its columns and their values.
#[derive(Debug, Clone)]
pub struct Record {
    names: Arc<[String]>,
    values: Vec<Value>,
}

impl Record {
    #[cfg_attr(
        not(any(feature = "postgres", feature = "mysql", feature = "sqlite")),
        allow(dead_code)
    )]
    pub(crate) fn new(names: Arc<[String]>, values: Vec<Value>) -> Self {
        Self { names, values }
    }

    /// The names of the columns.
    pub fn names(&self) -> &[String] {
        &self.names
    }

    /// The value of a column, by its name or its place from 0.
    ///
    /// Panics when there is no such column or it is of another type, which is a mistake in the
    /// query. [`Record::take`] gives an error instead.
    #[track_caller]
    pub fn get<C: Column, T: FromValue>(&self, column: C) -> T {
        let Some(i) = column.place(&self.names) else {
            panic!("There is no such column in the result. It has: {}.", self.names.join(", "));
        };
        let value = &self.values[i];
        T::from_value(value.clone()).unwrap_or_else(|| {
            let (name, wanted) = (&self.names[i], std::any::type_name::<T>());
            panic!("The column `{name}` holds {}, which does not fit {wanted}.", value.name())
        })
    }

    /// Takes the value of a column out of the row. An error names the column and the type.
    pub fn take<T: FromValue>(&mut self, name: &str) -> Result<T> {
        match self.names.iter().position(|column| column == name) {
            Some(i) => self.take_at(i),
            None => Err(Error::internal(format!(
                "There is no column `{name}` in the result. It has: {}.",
                self.names.join(", ")
            ))),
        }
    }

    /// Like [`Record::take`], but `None` when there is no such column.
    pub fn take_if_there<T: FromValue>(&mut self, name: &str) -> Result<Option<T>> {
        match self.names.iter().position(|column| column == name) {
            Some(i) => self.take_at(i).map(Some),
            None => Ok(None),
        }
    }

    /// Takes the value of a column by its place, counted from 0.
    pub fn take_at<T: FromValue>(&mut self, i: usize) -> Result<T> {
        let Some(value) = self.values.get_mut(i) else {
            return Err(Error::internal(format!(
                "Column {} was asked for, and the result has {}.",
                i + 1,
                self.names.len()
            )));
        };
        let value = std::mem::replace(value, Value::Null);
        let found = value.name();
        T::from_value(value).ok_or_else(|| {
            Error::internal(format!(
                "The column `{}` holds {found}, which does not fit {}.",
                self.names[i],
                std::any::type_name::<T>()
            ))
        })
    }
}

/// How a column is pointed at: by its name, or by its place from 0.
pub trait Column {
    #[doc(hidden)]
    fn place(&self, names: &[String]) -> Option<usize>;
}

impl Column for usize {
    fn place(&self, names: &[String]) -> Option<usize> {
        (*self < names.len()).then_some(*self)
    }
}

impl Column for &str {
    fn place(&self, names: &[String]) -> Option<usize> {
        names.iter().position(|name| name == self)
    }
}

/// What a row can be read as: `#[derive(Row)]` on a struct, or a tuple.
///
/// ```
/// use ax1s_db::Row;
///
/// #[derive(Row)]
/// struct Order {
///     id: i64,
///     #[col(rename = "customer_name")]
///     customer: String,
///     #[col(json)]
///     lines: Vec<String>,
///     #[col(default)]            // when the query does not give it
///     total: i64,
/// }
/// ```
#[diagnostic::on_unimplemented(
    message = "a row cannot be read as `{Self}`",
    note = "add `#[derive(Row)]` to it, or use `.value(…)` for a single column"
)]
pub trait Row: Sized {
    /// Reads the row.
    fn from_record(record: &mut Record) -> Result<Self>;
}

impl Row for Record {
    fn from_record(record: &mut Record) -> Result<Self> {
        Ok(record.clone())
    }
}

macro_rules! tuples {
    ($($($name:ident $i:tt),+;)*) => {$(
        impl<$($name: FromValue),+> Row for ($($name,)+) {
            fn from_record(record: &mut Record) -> Result<Self> {
                Ok(($(record.take_at::<$name>($i)?,)+))
            }
        }
    )*};
}

tuples! {
    A 0;
    A 0, B 1;
    A 0, B 1, C 2;
    A 0, B 1, C 2, D 3;
    A 0, B 1, C 2, D 3, E 4;
    A 0, B 1, C 2, D 3, E 4, F 5;
    A 0, B 1, C 2, D 3, E 4, F 5, G 6;
    A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7;
    A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7, I 8;
    A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7, I 8, J 9;
    A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7, I 8, J 9, K 10;
    A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7, I 8, J 9, K 10, L 11;
}
