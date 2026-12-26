//! What ran, and what has not.

use crate::{plan::Migration, table::Record};
use chrono::{DateTime, Utc};
use std::{fmt, time::Duration};

/// One file, from [`Migrations::status`](crate::Migrations::status).
///
/// Written out, it is a line such as `0002_orders.sql  done  2026-12-27 09:30:00  12ms`.
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub struct Status {
    /// The number it begins with.
    pub number: i64,
    /// The name of the file.
    pub name: String,
    /// Whether it ran.
    pub state: State,
    /// When it ran.
    pub ran_at: Option<DateTime<Utc>>,
    /// How long that took.
    pub took: Option<Duration>,
}

/// How it is with a file.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum State {
    /// It has not run yet.
    Waiting,
    /// It ran.
    Done,
    /// It ran, and was changed after that.
    Changed,
    /// It ran, and the file is no longer here.
    Missing,
    /// It is running now, or it failed halfway and the database may have a part of it.
    Unfinished,
}

impl fmt::Display for State {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.pad(match self {
            State::Waiting => "waiting",
            State::Done => "done",
            State::Changed => "changed",
            State::Missing => "missing",
            State::Unfinished => "unfinished",
        })
    }
}

impl fmt::Display for Status {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}  {}", self.name, self.state)?;
        if let Some(ran_at) = self.ran_at {
            write!(f, "  {}", ran_at.format("%Y-%m-%d %H:%M:%S"))?;
        }
        if let Some(took) = self.took {
            write!(f, "  {}ms", took.as_millis())?;
        }
        Ok(())
    }
}

pub(crate) fn of(files: &[Migration], records: &[Record]) -> Vec<Status> {
    let mut all: Vec<Status> = files
        .iter()
        .map(|file| {
            let record = records.iter().find(|record| record.number == file.number);
            let state = match record {
                None => State::Waiting,
                Some(record) if record.took_ms.is_none() => State::Unfinished,
                Some(record) if record.checksum != file.checksum => State::Changed,
                Some(_) => State::Done,
            };
            status(file.number, &file.file, state, record)
        })
        .collect();
    let gone = records
        .iter()
        .filter(|record| !files.iter().any(|f| f.number == record.number));
    all.extend(gone.map(|record| {
        let state = if record.took_ms.is_none() {
            State::Unfinished
        } else {
            State::Missing
        };
        status(record.number, &record.name, state, Some(record))
    }));
    all.sort_by_key(|status| status.number);
    all
}

fn status(number: i64, name: &str, state: State, record: Option<&Record>) -> Status {
    let took = record.and_then(|record| record.took_ms);
    Status {
        number,
        name: name.to_owned(),
        state,
        ran_at: record.and_then(|record| DateTime::from_timestamp_millis(record.ran_at)),
        took: took.map(|ms| Duration::from_millis(ms.try_into().unwrap_or(0))),
    }
}
