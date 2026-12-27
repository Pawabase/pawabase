//! Rows one at a time, so that a large answer is never in memory as a whole.

use crate::{Record, Result, Row};
use futures_core::Stream;
use std::{
    marker::PhantomData,
    pin::Pin,
    task::{Context, Poll},
};
use tokio::sync::mpsc;

/// The rows of [`Db::stream`](crate::Db::stream). It is also a [`Stream`].
///
/// The database waits when you are slower than it is. Stop early by dropping it.
pub struct Rows<T> {
    from: mpsc::Receiver<Result<Record>>,
    row: PhantomData<fn() -> T>,
}

impl<T: Row> Rows<T> {
    pub(crate) fn new(from: mpsc::Receiver<Result<Record>>) -> Self {
        Self { from, row: PhantomData }
    }

    /// The next row, or `None` after the last.
    pub async fn next(&mut self) -> Option<Result<T>> {
        let record = self.from.recv().await?;
        Some(record.and_then(|mut record| T::from_record(&mut record)))
    }
}

impl<T: Row> Stream for Rows<T> {
    type Item = Result<T>;

    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        self.from.poll_recv(cx).map(|record| {
            record.map(|record| record.and_then(|mut record| T::from_record(&mut record)))
        })
    }
}
