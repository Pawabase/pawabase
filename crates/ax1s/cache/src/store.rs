//! What a place to keep things must be able to do. Write one to keep them somewhere else.

use ax1s_core::Result;
use std::{pin::Pin, sync::Arc, time::Duration};

/// What the functions of a [`Store`] give: `Box::pin(async move { … })`.
pub type Answer<'a, T = ()> = Pin<Box<dyn Future<Output = Result<T>> + Send + 'a>>;

/// Something to keep.
#[derive(Debug, Clone)]
pub struct Item<'a> {
    /// Its full name, with the prefix. At most 505 bytes.
    pub key: &'a str,
    /// The text to keep, to be given back exactly as it is.
    pub value: Arc<str>,
    /// For how long, or until it is removed.
    pub keep: Option<Duration>,
    /// The tags it can be removed by, with the prefix.
    pub tags: &'a [String],
}

/// A place to keep things, for [`Cache::custom`](crate::Cache::custom).
///
/// Give errors of the kind `Unavailable` or `Timeout` when the place cannot be reached:
/// [`Cache::get_or`](crate::Cache::get_or) then leaves it alone for a second.
///
/// ```
/// use ax1s_cache::{Answer, Cache, Item, Store};
/// use std::sync::Arc;
///
/// /// Keeps nothing at all.
/// struct Nothing;
///
/// impl Store for Nothing {
///     fn get<'a>(&'a self, _: &'a str) -> Answer<'a, Option<Arc<str>>> {
///         Box::pin(async { Ok(None) })
///     }
///     fn set<'a>(&'a self, _: &'a [Item<'a>]) -> Answer<'a> {
///         Box::pin(async { Ok(()) })
///     }
///     fn add<'a>(&'a self, _: Item<'a>) -> Answer<'a, bool> {
///         Box::pin(async { Ok(true) })
///     }
///     fn increment<'a>(
///         &'a self,
///         _: &'a str,
///         by: i64,
///         _: Option<std::time::Duration>,
///     ) -> Answer<'a, i64> {
///         Box::pin(async move { Ok(by) })
///     }
///     fn remove<'a>(&'a self, _: &'a [&'a str]) -> Answer<'a, u64> {
///         Box::pin(async { Ok(0) })
///     }
///     fn remove_tag<'a>(&'a self, _: &'a str) -> Answer<'a> {
///         Box::pin(async { Ok(()) })
///     }
///     fn clear<'a>(&'a self, _: &'a str) -> Answer<'a> {
///         Box::pin(async { Ok(()) })
///     }
/// }
///
/// let cache = Cache::custom(Nothing).ttl("5m");
/// ```
pub trait Store: Send + Sync + 'static {
    /// The text of this key, unless its time is over.
    fn get<'a>(&'a self, key: &'a str) -> Answer<'a, Option<Arc<str>>>;

    /// The texts of these keys, in the same order.
    fn get_many<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, Vec<Option<Arc<str>>>> {
        Box::pin(async move {
            let mut found = Vec::with_capacity(keys.len());
            for key in keys {
                found.push(self.get(key).await?);
            }
            Ok(found)
        })
    }

    /// Keeps these, in place of what is there.
    fn set<'a>(&'a self, items: &'a [Item<'a>]) -> Answer<'a>;

    /// Keeps this only if nothing is there. Gives whether it did. Must be one step: of many that
    /// add the same key at once, exactly one gets `true`.
    fn add<'a>(&'a self, item: Item<'a>) -> Answer<'a, bool>;

    /// Adds to a number written in decimal, and gives what it is now. A missing one starts at 0
    /// and is kept for this long; one that is there keeps the time it has. Must be one step.
    fn increment<'a>(&'a self, key: &'a str, by: i64, keep: Option<Duration>) -> Answer<'a, i64>;

    /// Removes these, and gives how many were there.
    fn remove<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, u64>;

    /// Removes this key if it still has this value. It lets go of the lock around a load, so do it
    /// in one step if you can; as it stands here, it takes two.
    fn remove_if<'a>(&'a self, key: &'a str, value: &'a str) -> Answer<'a, bool> {
        Box::pin(async move {
            let same = self.get(key).await?.is_some_and(|found| *found == *value);
            Ok(same && self.remove(&[key]).await? > 0)
        })
    }

    /// Removes everything that was kept with this tag.
    fn remove_tag<'a>(&'a self, tag: &'a str) -> Answer<'a>;

    /// Removes every key that begins with this.
    fn clear<'a>(&'a self, prefix: &'a str) -> Answer<'a>;

    /// Whether other processes use it too. Then a load also takes a short lock in the store.
    fn shared(&self) -> bool {
        true
    }

    /// How many entries there are, when that costs nothing to know.
    fn size(&self) -> Option<usize> {
        None
    }
}
