//! What is written into a store: JSON, and in front of it, when needed, until when it is good.
//!
//! `~1767000000000:1767000060000~{"name":"Ada"}` is fresh until the first time (in milliseconds
//! since 1970) and gone at the second. JSON never begins with `~`, so both forms can be read.

use ax1s_core::{Error, Result};
use serde::{Serialize, de::DeserializeOwned};
use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

pub(crate) fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis() as u64
}

/// A text ready to be kept, and for how long.
pub(crate) struct Packed {
    pub text: Arc<str>,
    pub keep: Option<Duration>,
}

/// Writes a value. `timed` adds the times, which old values and near layers need. Whole numbers
/// stay bare, so that the store can count with them.
pub(crate) fn pack<T: Serialize + ?Sized>(
    value: &T,
    ttl: Option<Duration>,
    stale: Duration,
    timed: bool,
) -> Result<Packed> {
    let json = serde_json::to_string(value)?;
    let ttl = ttl.map(sensible);
    match ttl {
        Some(ttl) if timed && json.parse::<i64>().is_err() => {
            let keep = sensible(ttl.saturating_add(stale));
            let at = |wait: Duration| now().saturating_add(millis(wait));
            let text = format!("~{}:{}~{json}", at(ttl), at(keep)).into();
            Ok(Packed { text, keep: Some(keep) })
        }
        _ => Ok(Packed { text: json.into(), keep: ttl }),
    }
}

/// Stores count in milliseconds, and take neither none of them nor more than they can count.
pub(crate) fn sensible(ttl: Duration) -> Duration {
    ttl.clamp(Duration::from_millis(1), Duration::from_secs(100 * 365 * 86_400))
}

pub(crate) fn millis(time: Duration) -> u64 {
    u64::try_from(time.as_millis()).unwrap_or(u64::MAX)
}

/// A text that came out of a store.
pub(crate) struct Found {
    pub text: Arc<str>,
    json: usize,
    fresh: u64,
    gone: u64,
}

impl Found {
    pub fn new(text: Arc<str>) -> Self {
        let times = text.strip_prefix('~').and_then(|rest| {
            let (times, json) = rest.split_once('~')?;
            let (fresh, gone) = times.split_once(':')?;
            Some((text.len() - json.len(), fresh.parse().ok()?, gone.parse().ok()?))
        });
        let (json, fresh, gone) = times.unwrap_or((0, u64::MAX, u64::MAX));
        Self { text, json, fresh, gone }
    }

    /// Whether it is good, and not only something to fall back on.
    pub fn fresh(&self) -> bool {
        self.fresh == u64::MAX || self.fresh > now()
    }

    /// How long it may still be kept, if that is known.
    pub fn left(&self) -> Option<Duration> {
        let left = || Duration::from_millis(self.gone.saturating_sub(now()));
        (self.gone != u64::MAX).then(left)
    }

    pub fn read<T: DeserializeOwned>(&self, key: &str) -> Result<T> {
        serde_json::from_str(&self.text[self.json..]).map_err(|error| {
            Error::internal(format!("What is kept as {key:?} is not of the type asked for."))
                .because(error)
        })
    }
}
