//! The times of a cron expression.

use crate::DateTime;
use ax1s_core::{Error, Result};
use croner::{
    Cron,
    parser::{CronParser, FixedTimeRule, Year},
};
use std::fmt;

/// The times of a cron expression, without a scheduler: for schedules that you keep yourself, such
/// as those of your users in a database.
///
/// ```
/// use ax1s_scheduler::{CronTimes, Tz};
///
/// let mondays = CronTimes::read("0 9 * * mon")?;
/// let zone: Tz = "Africa/Lagos".parse().unwrap();
/// let saturday = chrono::DateTime::parse_from_rfc3339("2026-12-26T12:00:00Z").unwrap();
/// let saturday = saturday.with_timezone(&zone);
/// assert_eq!(mondays.after(saturday).unwrap().to_rfc3339(), "2026-12-28T09:00:00+01:00");
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Debug, Clone)]
pub struct CronTimes {
    cron: Box<Cron>,
    text: String,
}

impl CronTimes {
    /// Minute, hour, day, month and weekday, with seconds in front if you want.
    pub fn read(text: &str) -> Result<Self> {
        let cron = CronParser::builder()
            .year(Year::Disallowed)
            .fixed_time_rule(FixedTimeRule::NoWildcard)
            .build()
            .parse(text)
            .map_err(|error| {
                Error::invalid(format!("{text:?} is not a cron expression: {error}"))
            })?;
        Ok(Self { cron: Box::new(cron), text: text.trim().to_owned() })
    }

    /// The first time after this one, in the same zone. `None` when it never comes, as on
    /// 30 February.
    pub fn after(&self, time: DateTime) -> Option<DateTime> {
        self.cron.find_next_occurrence(&time, false).ok()
    }
}

impl fmt::Display for CronTimes {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.text)
    }
}
