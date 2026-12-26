//! One request, and many of them added up.

use chrono::{DateTime, Utc};
use serde_json::Value;

/// The upper ends of the groups answers are sorted into by how long they took, in microseconds.
///
/// One more group is for the rest. The groups are stored, so changing these ends makes old counts
/// mean something else.
const BOUNDS: [i64; 13] = [
    1_000, 2_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 2_500_000,
    5_000_000, 10_000_000,
];

/// A request that was answered.
pub struct Line {
    pub at: DateTime<Utc>,
    pub id: String,
    /// The part that answered, in our own words: `data`, `files`.
    pub service: &'static str,
    pub method: String,
    pub path: String,
    pub status: u16,
    /// How long it took, in microseconds.
    pub us: i32,
    pub ip: String,
    /// Who asked, as people know them: an email address, or a key's name.
    pub actor: Option<String>,
    /// The id of whoever is signed in.
    pub user: Option<String>,
    /// The program that asked, as it calls itself.
    pub agent: Option<String>,
    pub error: Option<String>,
    /// The id of the API key.
    pub key: Option<String>,
    pub role: &'static str,
    pub country: Option<String>,
    pub bytes_in: i64,
    pub bytes_out: i64,
    /// The steps it was answered in, with how long each took.
    pub spans: Vec<Value>,
}

/// Requests added up.
#[derive(Clone, Default)]
pub struct Sum {
    pub count: i64,
    /// Their microseconds together.
    pub us: i64,
    pub bytes_in: i64,
    pub bytes_out: i64,
    /// How many took so long, in the groups of [`BOUNDS`].
    pub latency: [i64; 14],
    /// How many were refused (4xx).
    pub refused: i64,
    /// How many failed (5xx).
    pub failed: i64,
}

impl Sum {
    pub fn add(&mut self, line: &Line) {
        self.count += 1;
        self.bytes_in += line.bytes_in;
        self.bytes_out += line.bytes_out;
        self.refused += i64::from((400..500).contains(&line.status));
        self.failed += i64::from(line.status >= 500);
        // A socket (101) stays open: how long says nothing about how fast the answer was.
        if line.status != 101 {
            let took = i64::from(line.us);
            let group = BOUNDS
                .iter()
                .position(|bound| took <= *bound)
                .unwrap_or(BOUNDS.len());
            self.us += took;
            self.latency[group] += 1;
        }
    }
}
