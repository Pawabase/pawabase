//! Time in steps: every chart is counted in slots of the same width, and both the SQL and the code must agree where one starts.

use chrono::DateTime;

/// A time as the pages read it.
pub fn said(t: i64) -> String {
    DateTime::from_timestamp(t, 0)
        .unwrap_or_default()
        .to_rfc3339()
}
/// SQL for the slot a time is in, as the seconds it starts at. `column` and `step` are always ours, never from a request.
pub fn slot(column: &str, step: i64) -> String {
    format!("(floor(extract(epoch FROM {column}) / {step}) * {step})::bigint")
}
/// How wide a step is for a span of this many minutes.
pub fn step_for(minutes: i64) -> i64 {
    match minutes {
        ..=180 => 60,
        ..=1440 => 300,
        _ => 3600,
    }
}
