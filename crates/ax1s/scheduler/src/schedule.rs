//! When a job runs: every so often, by a cron expression, or once.

use crate::DateTime;
use ax1s_core::{Error, Result, duration};
use chrono::{TimeDelta, TimeZone, Utc};
use croner::{
    Cron,
    parser::{CronParser, FixedTimeRule, Year},
};
use std::{fmt, time::Duration};

/// A century. Longer than this is a mistake, and would not fit in a date for long.
const LONGEST: Duration = Duration::from_secs(100 * 366 * 86_400);

/// A length of time: a [`Duration`], or a text such as `"30s"` or `"1h30m"`.
///
/// A text that cannot be read is an error when the scheduler starts, not a panic.
pub trait Interval {
    /// The length, if it can be read.
    fn read(self) -> Result<Duration>;
}

impl Interval for Duration {
    fn read(self) -> Result<Duration> {
        Ok(self)
    }
}

impl Interval for &str {
    fn read(self) -> Result<Duration> {
        duration::parse(self)
    }
}

impl Interval for String {
    fn read(self) -> Result<Duration> {
        duration::parse(&self)
    }
}

/// Reads a length that has to be at least a millisecond and at most a century.
pub(crate) fn length(interval: impl Interval) -> Result<Duration> {
    let length = interval.read()?;
    if length < Duration::from_millis(1) || length > LONGEST {
        return Err(Error::invalid(
            "The time has to be between a millisecond and a century.",
        ));
    }
    Ok(length)
}

#[derive(Debug, Clone)]
pub(crate) enum Schedule {
    /// `from` is where counting starts, in milliseconds since 1970. It is set at the start.
    Every {
        step: Duration,
        from: i64,
    },
    Cron {
        cron: Box<Cron>,
        text: String,
    },
    /// `at` is set at the start.
    Once {
        after: Duration,
        at: i64,
    },
}

impl Schedule {
    pub(crate) fn every(step: impl Interval) -> Result<Self> {
        Ok(Self::Every {
            step: length(step)?,
            from: 0,
        })
    }

    pub(crate) fn once(after: impl Interval) -> Result<Self> {
        Ok(Self::Once {
            after: length(after)?,
            at: 0,
        })
    }

    pub(crate) fn cron(text: &str) -> Result<Self> {
        let cron = CronParser::builder()
            .year(Year::Disallowed)
            .fixed_time_rule(FixedTimeRule::NoWildcard)
            .build()
            .parse(text)
            .map_err(|error| {
                Error::invalid(format!("{text:?} is not a cron expression: {error}"))
            })?;
        Ok(Self::Cron {
            cron: Box::new(cron),
            text: text.trim().to_owned(),
        })
    }

    /// `"09:00"` or `"09:00:30"`.
    pub(crate) fn daily(time: &str) -> Result<Self> {
        let wrong = || {
            Error::invalid(format!(
                "{time:?} is not a time of day. Write it as \"09:00\"."
            ))
        };
        let mut parts = [0u8; 3];
        let texts: Vec<&str> = time.trim().split(':').collect();
        if !(2..=3).contains(&texts.len()) {
            return Err(wrong());
        }
        for ((part, text), most) in parts.iter_mut().zip(texts).zip([23, 59, 59]) {
            let digits = matches!(text.len(), 1..=2) && text.bytes().all(|b| b.is_ascii_digit());
            *part = text
                .parse()
                .ok()
                .filter(|n| digits && *n <= most)
                .ok_or_else(wrong)?;
        }
        let [hour, minute, second] = parts;
        Self::cron(&format!("{second} {minute} {hour} * * *"))
    }

    /// Fixes what depends on when the scheduler started. Servers that share their work count from
    /// 1970 instead of from their own start, so that they all come to the same times.
    pub(crate) fn begin(&mut self, now: DateTime, shared: bool) {
        match self {
            Self::Every { from, .. } => *from = if shared { 0 } else { now.timestamp_millis() },
            Self::Once { after, at } => *at = now.timestamp_millis() + millis(*after),
            Self::Cron { .. } => {}
        }
    }

    /// Whether the time is the same on every server, so that they can share it.
    pub(crate) fn is_shared(&self) -> bool {
        !matches!(self, Self::Once { .. })
    }

    /// The first time after this one.
    pub(crate) fn next(&self, after: DateTime) -> Option<DateTime> {
        let now = after.timestamp_millis();
        let next = match self {
            Self::Every { step, from } => {
                let step = millis(*step);
                from + ((now - from).div_euclid(step) + 1) * step
            }
            Self::Once { at, .. } => Some(*at).filter(|at| *at > now)?,
            Self::Cron { cron, .. } => return cron.find_next_occurrence(&after, false).ok(),
        };
        Utc.timestamp_millis_opt(next)
            .single()
            .map(|time| time.with_timezone(&after.timezone()))
    }
}

/// Lengths are at most a century, so this always fits.
fn millis(duration: Duration) -> i64 {
    TimeDelta::from_std(duration).map_or(i64::MAX, |delta| delta.num_milliseconds())
}

impl fmt::Display for Schedule {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Every { step, .. } => write!(f, "every {step:?}"),
            Self::Cron { text, .. } => f.write_str(text),
            Self::Once { after, .. } => write!(f, "once, {after:?} after the start"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono_tz::{Africa::Lagos, Europe::Berlin, Tz};

    fn at(zone: Tz, text: &str) -> DateTime {
        chrono::DateTime::parse_from_rfc3339(text)
            .unwrap()
            .with_timezone(&zone)
    }

    /// The next times, written out.
    fn times(schedule: &Schedule, from: DateTime, count: usize) -> Vec<String> {
        let next = |time: &DateTime| schedule.next(*time);
        std::iter::successors(next(&from), next)
            .take(count)
            .map(|t| t.to_rfc3339())
            .collect()
    }

    #[test]
    fn a_cron_expression_is_in_the_zone() {
        let friday = at(Lagos, "2026-12-25T09:00:00+01:00");
        let weekdays = Schedule::cron("0 9 * * mon-fri").unwrap();
        assert_eq!(
            times(&weekdays, friday, 2),
            ["2026-12-28T09:00:00+01:00", "2026-12-29T09:00:00+01:00"]
        );
        let seconds = Schedule::cron("*/20 * * * * *").unwrap();
        assert_eq!(times(&seconds, friday, 1), ["2026-12-25T09:00:20+01:00"]);
    }

    #[test]
    fn an_hour_that_is_skipped_moves_the_run_to_its_end() {
        // In Berlin, 02:00 became 03:00 on 29 March 2026.
        let before = at(Berlin, "2026-03-28T12:00:00+01:00");
        let daily = Schedule::daily("02:30").unwrap();
        assert_eq!(
            times(&daily, before, 2),
            ["2026-03-29T03:00:00+02:00", "2026-03-30T02:30:00+02:00"]
        );
        let half_hours = Schedule::cron("*/30 * * * *").unwrap();
        assert_eq!(
            times(&half_hours, at(Berlin, "2026-03-29T01:10:00+01:00"), 2),
            ["2026-03-29T01:30:00+01:00", "2026-03-29T03:00:00+02:00"]
        );
    }

    #[test]
    fn an_hour_that_comes_twice_runs_a_daily_job_once() {
        // In Berlin, 03:00 became 02:00 on 25 October 2026.
        let before = at(Berlin, "2026-10-24T12:00:00+02:00");
        for schedule in [Schedule::daily("02:30"), Schedule::cron("30 2,14 * * *")] {
            let times = times(&schedule.unwrap(), before, 4);
            let night = times
                .iter()
                .filter(|t| t.starts_with("2026-10-25T02:30"))
                .count();
            assert_eq!(night, 1, "{times:?}");
        }
        // Something that runs every half hour does go on through both.
        let half_hours = Schedule::cron("*/30 * * * *").unwrap();
        assert_eq!(
            times(&half_hours, at(Berlin, "2026-10-25T02:10:00+02:00"), 4),
            [
                "2026-10-25T02:30:00+02:00",
                "2026-10-25T02:00:00+01:00",
                "2026-10-25T02:30:00+01:00",
                "2026-10-25T03:00:00+01:00"
            ]
        );
    }

    #[test]
    fn servers_that_share_agree_on_the_times_of_every() {
        let next = |start: &str, shared| {
            let start = at(Lagos, start);
            let mut every = Schedule::every("10m").unwrap();
            every.begin(start, shared);
            every.next(start).unwrap().format("%H:%M:%S").to_string()
        };
        assert_eq!(next("2026-12-25T09:03:07+01:00", true), "09:10:00");
        assert_eq!(next("2026-12-25T09:08:59+01:00", true), "09:10:00");
        assert_eq!(next("2026-12-25T09:03:07+01:00", false), "09:13:07");
    }

    #[test]
    fn what_cannot_be_read_is_an_error() {
        for text in [
            "",
            "9",
            "24:00",
            "09:60",
            "09:00:60",
            "9am",
            "+9:00",
            "09:00:00:00",
            ":",
        ] {
            assert!(Schedule::daily(text).is_err(), "{text}");
        }
        for text in [
            "",
            "* * * *",
            "61 * * * *",
            "0 9 * * someday",
            "0 0 0 1 1 * 2020",
        ] {
            assert!(Schedule::cron(text).is_err(), "{text}");
        }
        assert!(Schedule::every("0s").is_err() && Schedule::every("99999999d").is_err());
    }
}
