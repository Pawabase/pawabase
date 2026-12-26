//! When a schedule runs next.

use std::str::FromStr;

use chrono::{DateTime, TimeDelta, Utc};
use chrono_tz::Tz;
use croner::Cron;
use kernel::{Error, Result};

/// The shortest a schedule may repeat after, in seconds.
pub const SHORTEST: i32 = 10;

/// The longest: 31 days.
pub const LONGEST: i32 = 31 * 24 * 3600;

/// Reads a cron expression of five parts.
pub fn cron(text: &str) -> Result<Cron> {
    let wrong = || {
        Error::invalid("That is not a cron expression: five parts, such as 0 9 * * 1.")
            .code("invalid_cron")
    };
    if text.split_whitespace().count() != 5 || text.len() > 100 {
        return Err(wrong());
    }
    Cron::from_str(text).map_err(|_| wrong())
}

/// Reads the name of a time zone.
pub fn zone(name: &str) -> Result<Tz> {
    name.parse().map_err(|_| {
        Error::invalid(format!("There is no time zone called \"{name}\".")).code("invalid_timezone")
    })
}
/// The first time after `after`: what was missed in between is not made up for one by one.
pub fn next(
    expression: Option<&str>,
    every: Option<i32>,
    timezone: &str,
    planned: Option<DateTime<Utc>>,
    after: DateTime<Utc>,
) -> Result<DateTime<Utc>> {
    if let Some(every) = every {
        let (every, from) = (i64::from(every.max(1)), planned.unwrap_or(after));
        // keeps its rhythm, however late it is
        let steps = ((after - from).num_seconds().div_euclid(every) + 1).max(1);
        return Ok(from + TimeDelta::seconds(steps * every));
    }
    let after = after.with_timezone(&zone(timezone)?);
    cron(expression.unwrap_or_default())?
        .find_next_occurrence(&after, false)
        .map(|t| t.to_utc())
        .map_err(|_| Error::invalid("That time never comes.").code("invalid_cron"))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn at(text: &str) -> DateTime<Utc> {
        text.parse().unwrap()
    }
    #[test]
    fn times() {
        assert_eq!(
            next(
                Some("0 9 * * 1"),
                None,
                "Africa/Lagos",
                None,
                at("2026-12-26T12:00:00Z")
            )
            .unwrap(),
            at("2026-12-28T08:00:00Z")
        );
        // Berlin goes to summer time on 2027-03-28 at 2:00
        assert_eq!(
            next(
                Some("0 9 * * *"),
                None,
                "Europe/Berlin",
                None,
                at("2027-03-27T12:00:00Z")
            )
            .unwrap(),
            at("2027-03-28T07:00:00Z")
        );
        // three hours late: once, and then in rhythm
        assert_eq!(
            next(
                None,
                Some(3600),
                "UTC",
                Some(at("2026-01-01T00:00:00Z")),
                at("2026-01-01T03:10:00Z")
            )
            .unwrap(),
            at("2026-01-01T04:00:00Z")
        );
        assert!(
            cron("* * * * * *").is_err()
                && cron("99 * * * *").is_err()
                && zone("Mars/Base").is_err()
        );
        assert!(
            next(
                Some("0 0 30 2 *"),
                None,
                "UTC",
                None,
                at("2026-01-01T00:00:00Z")
            )
            .is_err()
        );
    }
}
