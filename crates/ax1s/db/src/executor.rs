//! What a [`Db`](crate::Db) and a [`Tx`](crate::Tx) have in common.

use crate::{Engine, Record, Result, Sql};
use std::pin::Pin;

/// A future in a box, with a [`Result`] at its end.
pub type Later<'a, T> = Pin<Box<dyn Future<Output = Result<T>> + Send + 'a>>;

/// A [`Db`](crate::Db) or a [`Tx`](crate::Tx). Take `&dyn Executor` where either will do.
///
/// ```
/// use ax1s_db::{Executor, Result, sql};
///
/// async fn rename(db: &dyn Executor, id: i64, name: &str) -> Result<u64> {
///     db.run(sql!("update users set name = {name} where id = {id}")).await
/// }
/// ```
pub trait Executor: Send + Sync {
    /// Which database it is.
    fn engine(&self) -> Engine;

    /// Every row of a query, unread.
    fn fetch(&self, sql: Sql) -> Later<'_, Vec<Record>>;

    /// Runs a statement and says how many rows it changed.
    fn execute(&self, sql: Sql) -> Later<'_, u64>;

    /// Runs several statements, without values. There is no time limit.
    fn script<'a>(&'a self, text: &'a str) -> Later<'a, ()>;
}

/// The queries, on everything that can run them. Methods and not a trait, so nothing has to be
/// imported to use them.
macro_rules! queries {
    ($type:ty) => {
        impl $type {
            /// Every row.
            pub async fn all<T: $crate::Row>(&self, sql: $crate::Sql) -> $crate::Result<Vec<T>> {
                let mut rows = $crate::Executor::fetch(self, sql).await?;
                rows.iter_mut().map(T::from_record).collect()
            }

            /// The first row, or a `not_found` error.
            pub async fn one<T: $crate::Row>(&self, sql: $crate::Sql) -> $crate::Result<T> {
                ax1s_core::OrError::or_not_found(self.maybe(sql).await?, "This does not exist.")
            }

            /// The first row, if there is one.
            pub async fn maybe<T: $crate::Row>(
                &self,
                sql: $crate::Sql,
            ) -> $crate::Result<Option<T>> {
                let mut rows = $crate::Executor::fetch(self, sql).await?;
                rows.first_mut().map(T::from_record).transpose()
            }

            /// The first column of the first row, or a `not_found` error.
            pub async fn value<T: $crate::FromValue>(&self, sql: $crate::Sql) -> $crate::Result<T> {
                ax1s_core::OrError::or_not_found(
                    self.maybe_value(sql).await?,
                    "This does not exist.",
                )
            }

            /// The first column of the first row, if there is one.
            pub async fn maybe_value<T: $crate::FromValue>(
                &self,
                sql: $crate::Sql,
            ) -> $crate::Result<Option<T>> {
                let mut rows = $crate::Executor::fetch(self, sql).await?;
                rows.first_mut().map(|row| row.take_at(0)).transpose()
            }

            /// The first column of every row.
            pub async fn values<T: $crate::FromValue>(
                &self,
                sql: $crate::Sql,
            ) -> $crate::Result<Vec<T>> {
                let mut rows = $crate::Executor::fetch(self, sql).await?;
                rows.iter_mut().map(|row| row.take_at(0)).collect()
            }

            /// Runs a statement and says how many rows it changed.
            pub async fn run(&self, sql: $crate::Sql) -> $crate::Result<u64> {
                $crate::Executor::execute(self, sql).await
            }
        }
    };
}
pub(crate) use queries;

queries!(dyn Executor + '_);
