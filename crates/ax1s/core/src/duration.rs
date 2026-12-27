//! Durations the way you say them: `"250ms"`, `"30s"`, `"5m"`, `"1h30m"`, `"7d"`.

use crate::{Error, Result};
use std::time::Duration;

/// A [`Duration`], or a text such as `"5m"` written in your code.
///
/// Text from anyone else goes through [`parse`], which gives an error instead of a panic.
pub trait IntoDuration {
    /// # Panics
    /// When a text in the code is not a duration.
    fn into_duration(self) -> Duration;
}

impl IntoDuration for Duration {
    fn into_duration(self) -> Duration {
        self
    }
}

impl IntoDuration for &'static str {
    #[track_caller]
    fn into_duration(self) -> Duration {
        match parse(self) {
            Ok(duration) => duration,
            Err(error) => panic!("{error}"),
        }
    }
}

/// Reads a duration: numbers followed by `ms`, `s`, `m`, `h`, `d` or `w`.
///
/// ```
/// use std::time::Duration;
/// assert_eq!(ax1s_core::duration::parse("1h30m").unwrap(), Duration::from_secs(5400));
/// assert!(ax1s_core::duration::parse("soon").is_err());
/// ```
pub fn parse(text: &str) -> Result<Duration> {
    read(text.trim()).ok_or_else(|| {
        Error::invalid(format!(
            "{text:?} is not a duration. Write it as \"30s\", \"5m\" or \"1h30m\"."
        ))
    })
}

fn read(mut rest: &str) -> Option<Duration> {
    if rest.is_empty() {
        return None;
    }
    let mut total = Duration::ZERO;
    while !rest.is_empty() {
        let digits = rest.find(|c: char| !c.is_ascii_digit())?;
        let number: u64 = rest[..digits].parse().ok()?;
        rest = &rest[digits..];
        let end = rest.find(|c: char| !c.is_ascii_alphabetic()).unwrap_or(rest.len());
        let unit = match &rest[..end] {
            "ms" => 1,
            "s" => 1_000,
            "m" => 60_000,
            "h" => 3_600_000,
            "d" => 86_400_000,
            "w" => 604_800_000,
            _ => return None,
        };
        total = total.checked_add(Duration::from_millis(number.checked_mul(unit)?))?;
        rest = rest[end..].trim_start();
    }
    Some(total)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_people_write() {
        for (text, ms) in
            [("250ms", 250), ("30s", 30_000), ("1h30m", 5_400_000), ("1d 2h", 93_600_000)]
        {
            assert_eq!(parse(text).unwrap().as_millis(), ms);
        }
        for text in ["", "5", "m", "5 m", "-1s", "5x", "99999999999999999999s", "é", "1é"] {
            assert!(parse(text).is_err(), "{text}");
        }
    }
}
