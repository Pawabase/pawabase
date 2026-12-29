//! What addresses did a moment ago, and what the checks did by the hour.
//!
//! In this server's memory, like the other limits: with two servers each judges what it saw. It is
//! empty again after a restart. Emails and tokens are only here as hashes.

use std::{
    collections::HashMap,
    sync::{Mutex, MutexGuard},
    time::{Duration, Instant},
};

use chrono::Utc;
use serde_json::{Map, Value, json};

use super::{ACTIONS, is_form};

/// More words than this are looked through for those whose time is over.
const MANY: usize = 20_000;
/// And more are not taken: a flood must not fill the server.
const MOST: usize = 500_000;
/// Forms are counted by name; anyone can make names up, so only so many are.
const MOST_FORMS: usize = 50;
const HOURS_KEPT: i64 = 8 * 24;
/// What can come of a request.
const OUTCOMES: [&str; 6] = ["challenged", "passed", "failed", "blocked", "cleared", "unverified"];

#[derive(Clone, Copy)]
struct Word {
    ends: Instant,
    count: u32,
}

#[derive(Default)]
struct Words {
    all: HashMap<String, Word>,
    /// Looking through all of them again is worth it from this many.
    sweep_at: usize,
}

/// Outcomes by hour, then by action.
type Hours = HashMap<i64, HashMap<String, [u64; 6]>>;

#[derive(Default)]
pub struct Memory {
    words: Mutex<Words>,
    hours: Mutex<Hours>,
}

fn open<T>(lock: &Mutex<T>) -> MutexGuard<'_, T> {
    lock.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl Memory {
    /// Counts one more of `word`, which is forgotten `keep` after its first, and says how many
    /// there are.
    pub fn add(&self, word: &str, keep: Duration) -> u32 {
        let now = Instant::now();
        let mut words = open(&self.words);
        if let Some(known) = words.all.get_mut(word)
            && known.ends > now
        {
            known.count = known.count.saturating_add(1);
            return known.count;
        }
        if words.all.len() >= words.sweep_at.max(MANY) {
            words.all.retain(|_, word| word.ends > now);
            words.sweep_at = words.all.len() * 2;
        }
        if words.all.len() < MOST {
            words.all.insert(word.to_owned(), Word { ends: now + keep, count: 1 });
        }
        1
    }

    /// How many there are of `word`.
    pub fn count(&self, word: &str) -> u32 {
        let now = Instant::now();
        open(&self.words).all.get(word).filter(|word| word.ends > now).map_or(0, |word| word.count)
    }

    /// How long `word` is still kept.
    pub fn left(&self, word: &str) -> Option<Duration> {
        open(&self.words).all.get(word)?.ends.checked_duration_since(Instant::now())
    }

    /// Whether this is the first time within `keep`. That is how something is used up.
    pub fn first(&self, word: &str, keep: Duration) -> bool {
        self.add(word, keep) == 1
    }

    pub fn forget(&self, word: &str) {
        open(&self.words).all.remove(word);
    }

    /// The addresses that are blocked now, and until when.
    pub fn blocked(&self) -> Vec<Value> {
        let now = Instant::now();
        let mut found: Vec<(String, i64)> = open(&self.words)
            .all
            .iter()
            .filter(|(_, word)| word.ends > now)
            .filter_map(|(name, word)| {
                let until = Utc::now().timestamp() + (word.ends - now).as_secs() as i64;
                Some((name.strip_prefix("block:")?.to_owned(), until))
            })
            .collect();
        found.sort_by_key(|(_, until)| *until);
        found
            .into_iter()
            .take(100)
            .map(|(address, until)| json!({"address": address, "until": until}))
            .collect()
    }

    /// Lets an address start anew.
    pub fn unblock(&self, address: &str) {
        for what in ["block", "fail", "bad", "made", "mail", "accounts", "ask", "form"] {
            self.forget(&format!("{what}:{address}"));
        }
    }

    /// Notes what came of a request.
    pub fn outcome(&self, action: &str, outcome: &str) {
        let Some(at) = OUTCOMES.iter().position(|known| *known == outcome) else {
            return;
        };
        let hour = Utc::now().timestamp() / 3600;
        let mut hours = open(&self.hours);
        if !hours.contains_key(&hour) {
            hours.retain(|kept, _| *kept > hour - HOURS_KEPT);
        }
        let counts = hours.entry(hour).or_default();
        let mut add = |name: String| counts.entry(name).or_default()[at] += 1;
        if is_form(action) {
            add("forms".into());
            let name = format!("form:{action}");
            let forms = counts.keys().filter(|name| name.starts_with("form:")).count();
            if counts.contains_key(&name) || forms < MOST_FORMS {
                counts.entry(name).or_default()[at] += 1;
            }
        } else {
            add(action.into());
        }
    }

    /// The last hours one by one, all of them together, and by action and form.
    pub fn statistics(&self, hours: i64) -> Value {
        let now = Utc::now().timestamp() / 3600;
        let kept = open(&self.hours);
        let named = |counts: &[u64; 6]| -> Map<String, Value> {
            OUTCOMES.iter().zip(counts).map(|(name, n)| ((*name).into(), json!(n))).collect()
        };
        let mut split: HashMap<&str, [u64; 6]> = HashMap::new();
        let (mut series, mut totals) = (vec![], [0; 6]);
        for hour in now - hours + 1..=now {
            let mut all = [0; 6];
            for (name, counts) in kept.get(&hour).into_iter().flatten() {
                let sum = split.entry(name).or_default();
                for at in 0..6 {
                    sum[at] += counts[at];
                    // a form is in "forms" already
                    if !name.starts_with("form:") {
                        all[at] += counts[at];
                    }
                }
            }
            (0..6).for_each(|at| totals[at] += all[at]);
            let mut row = named(&all);
            row.insert("at".into(), json!(hour * 3600));
            series.push(row);
        }
        let by_action: Map<String, Value> = ACTIONS
            .iter()
            .map(|(name, _)| *name)
            .chain(["forms"])
            .map(|name| (name.into(), named(&split.get(name).copied().unwrap_or_default()).into()))
            .collect();
        let forms: Map<String, Value> = split
            .iter()
            .filter_map(|(name, counts)| {
                Some((name.strip_prefix("form:")?.into(), named(counts).into()))
            })
            .collect();
        json!({
            "hours": hours,
            "totals": named(&totals),
            "series": series,
            "by_action": by_action,
            "forms": forms,
        })
    }
}
