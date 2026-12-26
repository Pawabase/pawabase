//! How often a schedule runs, in the words people use.

use kernel::{Error, Result};
use serde::Deserialize;

use crate::triggers::times;

/// `every` as people write it: a number of seconds, or `90s`, `5m`, `2h`, `1d`.
#[derive(Clone, Deserialize)]
#[serde(untagged)]
pub enum Every {
    Seconds(i32),
    Text(String),
}
impl Every {
    /// The same in seconds, when a schedule may run that often.
    pub fn seconds(&self) -> Result<i32> {
        let seconds = match self {
            Self::Seconds(n) => Some(*n),
            Self::Text(text) => {
                let text = text.trim();
                let (number, unit) = text.split_at(
                    text.find(|c: char| !c.is_ascii_digit())
                        .unwrap_or(text.len()),
                );
                let unit = match unit.trim() {
                    "" | "s" => Some(1),
                    "m" => Some(60),
                    "h" => Some(3600),
                    "d" => Some(86400),
                    _ => None,
                };
                number
                    .parse::<i32>()
                    .ok()
                    .zip(unit)
                    .and_then(|(n, unit)| n.checked_mul(unit))
            }
        };
        seconds
            .filter(|s| (times::SHORTEST..=times::LONGEST).contains(s))
            .ok_or_else(|| {
                Error::invalid(format!(
                    "Say how often, from every {} seconds to every 31 days: 30s, 5m, 2h, 1d.",
                    times::SHORTEST
                ))
                .code("invalid_every")
            })
    }
}
