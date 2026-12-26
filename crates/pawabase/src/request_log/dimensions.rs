//! Requests counted by route, address, key, country, status and program, five minutes at a time.

use std::collections::HashMap;

use chrono::{DateTime, Utc};

use super::{
    line::{Line, Sum},
    naming::{agent_of, known_as, route_of},
    start_of,
};

/// So many names of one kind are told apart between two writes. A flood from a million addresses
/// must not become a million rows, so the rest are counted together as `(other)`.
const MOST_NAMES: usize = 2000;
const KINDS: usize = 6;

/// The five minutes, what is counted by, and the name.
pub type Key = (DateTime<Utc>, &'static str, String);

#[derive(Default)]
pub struct Dimensions(HashMap<Key, Sum>);

impl Dimensions {
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn gather(&mut self, lines: &[Line]) {
        for line in lines {
            let bucket = start_of(line.at, 5);
            let route = format!(
                "{} {} {}",
                known_as(line.service),
                line.method,
                route_of(&line.path)
            );
            let named: [(&'static str, Option<String>); KINDS] = [
                ("route", Some(route)),
                ("ip", Some(line.ip.clone()).filter(|ip| !ip.is_empty())),
                ("key", line.key.clone()),
                ("country", line.country.clone()),
                ("status", Some(line.status.to_string())),
                ("agent", Some(agent_of(line.agent.as_deref()).into())),
            ];
            let full = self.0.len() > MOST_NAMES * KINDS;
            for (kind, name) in named {
                let Some(name) = name else { continue };
                let mut key = (bucket, kind, name);
                if full && !self.0.contains_key(&key) {
                    key.2 = "(other)".into();
                }
                self.0.entry(key).or_default().add(line);
            }
        }
    }

    /// The counts in the order of their key. Two servers writing the same rows then lock them in
    /// the same order, so neither waits for the other forever.
    pub fn into_sorted(self) -> Vec<(Key, Sum)> {
        let mut all: Vec<_> = self.0.into_iter().collect();
        all.sort_by(|a, b| a.0.cmp(&b.0));
        all
    }
}
