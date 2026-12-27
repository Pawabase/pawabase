//! Which files there are.

use crate::{Info, Page, Storage, backend::Listing};
use ax1s_core::Result;
use futures_util::{
    Stream, StreamExt, TryStreamExt,
    stream::{self, BoxStream},
};
use std::{
    fmt,
    future::IntoFuture,
    pin::Pin,
    task::{Context, Poll},
};

/// Files to be listed. Awaited, it gives one [`Page`]. See [`Storage::list`].
#[must_use = "it is only listed with `.await`, `.all()` or `.pages()`"]
#[derive(Debug, Clone)]
pub struct List {
    files: Storage,
    listing: Listing,
}

impl List {
    pub(crate) fn new(files: &Storage, prefix: String) -> Self {
        let listing = Listing { prefix, limit: 1000, ..Listing::default() };
        Self { files: files.clone(), listing }
    }

    /// Does not look into folders, and names them instead.
    pub fn folders(mut self) -> Self {
        self.listing.folders = true;
        self
    }

    /// How many on a page: up to 1000, which is also what you get without this.
    pub fn limit(mut self, count: usize) -> Self {
        self.listing.limit = count.clamp(1, 1000);
        self
    }

    /// Goes on where another page ended: with its `next`.
    pub fn after(mut self, next: impl Into<Option<String>>) -> Self {
        self.listing.after = next.into();
        self
    }

    /// Every file, one after the other. The pages are asked for on the way.
    pub fn all(self) -> Many<Info> {
        let files = self.pages().0.map_ok(|page| stream::iter(page.files).map(Ok));
        Many(files.try_flatten().boxed())
    }

    /// Every page, one after the other.
    pub fn pages(self) -> Many<Page> {
        let pages = stream::try_unfold(Some(self), async |list| {
            let Some(list) = list else { return Ok(None) };
            let page = list.clone().page().await?;
            let next = page.next.clone().map(|next| list.after(next));
            Ok(Some((page, next)))
        });
        Many(pages.boxed())
    }

    async fn page(mut self) -> Result<Page> {
        self.listing.prefix = self.files.full_prefix(&self.listing.prefix)?;
        let mut page = self.files.backend.list(&self.listing).await?;
        if !self.files.prefix.is_empty() {
            page.files = page.files.into_iter().map(|info| self.files.own(info)).collect();
            for folder in &mut page.folders {
                *folder = self.files.short(folder).into_owned();
            }
        }
        Ok(page)
    }
}

impl IntoFuture for List {
    type Output = Result<Page>;
    type IntoFuture = Pin<Box<dyn Future<Output = Result<Page>> + Send>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(self.page())
    }
}

/// Files, or pages of them, one after the other. It is a `Stream`.
pub struct Many<T>(BoxStream<'static, Result<T>>);

impl<T> Many<T> {
    /// The next one, or `None` at the end.
    pub async fn next(&mut self) -> Option<Result<T>> {
        self.0.next().await
    }
}

impl<T> Stream for Many<T> {
    type Item = Result<T>;

    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Result<T>>> {
        self.0.poll_next_unpin(cx)
    }
}

impl<T> fmt::Debug for Many<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Many")
    }
}
