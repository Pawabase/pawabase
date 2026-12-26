//! Counts that were added up beforehand: how many requests, how long they took, and how large they were.
//!
//! How long requests took is kept as fourteen counts, one for each range of durations. That adds up over any span of time, which a percentile does not; the
//! percentiles are worked out from the counts at the end.

use serde_json::{Map, Value, json};
use tokio_postgres::Row;

use crate::logs::times::said;

/// Where each range of durations ends, in microseconds. The last range has no end.
const BOUNDS: [i64; 13] = [
    1_000, 2_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 2_500_000,
    5_000_000, 10_000_000,
];

/// Requests added up. Sizes are bytes and times microseconds.
#[derive(Clone, Default)]
pub struct Sum {
    pub n: i64,
    pub us: i64,
    pub bytes_in: i64,
    pub bytes_out: i64,
    /// Answers of 400 to 499.
    pub e4: i64,
    /// Answers of 500 and more.
    pub e5: i64,
    /// How many took how long, by the ranges of `BOUNDS`.
    pub lat: Vec<i64>,
}
/// The columns of one, in the order it reads them.
pub const SUMS: &str = "sum(n)::bigint, sum(dur_us)::bigint, sum(bytes_in)::bigint, \
             sum(bytes_out)::bigint, ARRAY[sum(lat[1]), sum(lat[2]), sum(lat[3]), sum(lat[4]), \
             sum(lat[5]), sum(lat[6]), sum(lat[7]), sum(lat[8]), sum(lat[9]), sum(lat[10]), \
             sum(lat[11]), sum(lat[12]), sum(lat[13]), sum(lat[14])]::bigint[]";
impl Sum {
    /// Reads one from a row, from the column `at` on, in the order of `SUMS`.
    pub fn read(r: &Row, at: usize) -> Self {
        Self {
            n: r.get(at),
            us: r.get(at + 1),
            bytes_in: r.get(at + 2),
            bytes_out: r.get(at + 3),
            lat: r.get(at + 4),
            e4: 0,
            e5: 0,
        }
    }
    /// One whose answers were all of the class `cls`: 4 are the caller's errors, 5 ours.
    pub fn of(r: &Row, at: usize, cls: i16) -> Self {
        let sum = Self::read(r, at);
        Self {
            e4: if cls == 4 { sum.n } else { 0 },
            e5: if cls == 5 { sum.n } else { 0 },
            ..sum
        }
    }
    /// Adds another one to this.
    pub fn add(&mut self, other: &Self) {
        for (a, b) in [
            (&mut self.n, other.n),
            (&mut self.us, other.us),
            (&mut self.bytes_in, other.bytes_in),
            (&mut self.bytes_out, other.bytes_out),
            (&mut self.e4, other.e4),
            (&mut self.e5, other.e5),
        ] {
            *a += b;
        }
        self.lat.resize(14, 0);
        for (a, b) in self.lat.iter_mut().zip(&other.lat) {
            *a += b;
        }
    }
    /// How long the slowest of a `part` of them took, guessed inside the group it is in.
    pub fn percentile(&self, part: f64) -> f64 {
        let total: i64 = self.lat.iter().sum();
        if total == 0 {
            return 0.0;
        }
        let (target, mut seen, mut low) = (part * total as f64, 0.0, 0.0);
        for (i, count) in self.lat.iter().enumerate() {
            let (high, count) = (
                BOUNDS.get(i).map_or(20_000_000.0, |b| *b as f64),
                *count as f64,
            );
            if count > 0.0 && seen + count >= target {
                return (low + (high - low) * ((target - seen) / count)) / 1000.0;
            }
            seen += count;
            low = high;
        }
        10_000.0
    }
    /// As the pages show it. Times are in milliseconds.
    pub fn view(&self) -> Map<String, Value> {
        let timed: i64 = self.lat.iter().sum();
        let Value::Object(view) = json!({
            "requests": self.n,
            "server_errors": self.e5,
            "client_errors": self.e4,
            "error_rate": if self.n > 0 { self.e5 as f64 / self.n as f64 } else { 0.0 },
            "avg_ms": if timed > 0 { self.us as f64 / timed as f64 / 1000.0 } else { 0.0 },
            "p50_ms": self.percentile(0.5),
            "p95_ms": self.percentile(0.95),
            "p99_ms": self.percentile(0.99),
            "bytes_in": self.bytes_in,
            "bytes_out": self.bytes_out
        }) else {
            return Map::new();
        };
        view
    }
    /// One point of a chart: the same, with the time it is for.
    pub fn at(&self, t: i64) -> Value {
        let mut v = self.view();
        v.insert("t".into(), said(t).into());
        Value::Object(v)
    }
}
