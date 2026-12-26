//! A trigger, checked and ready to be written down.

use chrono::{DateTime, Utc};
use kernel::{Error, Result};

use crate::names;
use crate::triggers::times;

/// A whole trigger, checked.
pub struct Plan {
    pub event: Option<String>,
    pub cron: Option<String>,
    pub every: Option<i32>,
    pub timezone: String,
    pub next_at: Option<DateTime<Utc>>,
}
impl Plan {
    /// One that waits for an event.
    pub fn event(event: Option<String>) -> Result<Self> {
        let event = event
            .ok_or_else(|| Error::invalid("Say which event starts it.").code("invalid_event"))?;
        names::events(&event)?;
        Ok(Self {
            event: Some(event),
            cron: None,
            every: None,
            timezone: "UTC".into(),
            next_at: None,
        })
    }
    /// One that runs by the clock: by a cron expression or every so often.
    pub fn schedule(cron: Option<String>, every: Option<i32>, timezone: String) -> Result<Self> {
        if cron.is_some() == every.is_some() {
            return Err(Error::invalid("Send either cron or every.").code("invalid_schedule"));
        }
        times::zone(&timezone)?;
        let next_at = Some(times::next(
            cron.as_deref(),
            every,
            &timezone,
            None,
            Utc::now(),
        )?);
        Ok(Self {
            event: None,
            cron,
            every,
            timezone,
            next_at,
        })
    }
}
