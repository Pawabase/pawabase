//! One rule: who may subscribe, publish, be present and read what was said, by the channel's
//! name.
//!
//! In a rule's policies `$record.channel` is the channel's name, `$record.segments` its parts
//! between colons, and `$input` what is published.

use kernel::{App, Result, policy::Cond};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    channels::pattern::{PATTERN_VARIABLES, fill_variables, pattern_matches},
    connections::identity::Identity,
};

/// Messages a channel keeps when its rule says nothing.
pub const DEFAULT_KEEP: i32 = 50;

/// How long they are kept then: a day.
pub const DEFAULT_KEEP_SECONDS: i32 = 86_400;

/// The most a channel can keep.
pub const MOST_KEPT: i32 = 1_000;

/// What someone wants to do on a channel. The numbers are places in `Rule::conds`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Subscribe,
    Publish,
    Presence,
    History,
}

/// One rule: its policies as they were written, and as they are evaluated.
#[derive(Clone, Debug, Serialize)]
pub struct Rule {
    pub pattern: String,
    pub subscribe: Value,
    pub publish: Value,
    pub presence: Option<Value>,
    pub history: Option<Value>,
    /// How many messages are kept, and for how long.
    pub keep: i32,
    pub keep_seconds: i32,
    pub description: String,
    /// Listeners at once, messages a second from one sender, and bytes in one message. 0: no
    /// limit of its own.
    pub most: i32,
    pub rate: i32,
    pub max_bytes: i32,
    #[serde(skip)]
    pub(crate) conds: [Cond; 4],
}

impl Rule {
    /// Reads the policies. Without one of their own, presence and history follow `subscribe`.
    pub fn new(
        pattern: String,
        subscribe: Value,
        publish: Value,
        presence: Option<Value>,
        history: Option<Value>,
        keep: i32,
        keep_seconds: i32,
        description: String,
    ) -> Result<Self> {
        let first = Cond::read(&subscribe)?;
        let or_first =
            |given: &Option<Value>| given.as_ref().map_or_else(|| Ok(first.clone()), Cond::read);
        let conds = [
            first.clone(),
            Cond::read(&publish)?,
            or_first(&presence)?,
            or_first(&history)?,
        ];
        Ok(Self {
            pattern,
            subscribe,
            publish,
            presence,
            history,
            keep,
            keep_seconds,
            description,
            most: 0,
            rate: 0,
            max_bytes: 0,
            conds,
        })
    }

    /// The same rule with limits of its own.
    pub fn limits(mut self, most: i32, rate: i32, max_bytes: i32) -> Self {
        (self.most, self.rate, self.max_bytes) = (most, rate, max_bytes);
        self
    }

    /// Whether the rule holds for a channel. `inbox:{{ auth.user_id }}` holds for everyone's
    /// inbox: someone else's is covered by it too, and closed to them.
    pub(crate) fn matches(&self, channel: &str) -> bool {
        pattern_matches(&fill_variables(&self.pattern, "*"), channel)
    }

    /// Whether the channel is one of theirs, when the pattern speaks of whoever asks.
    ///
    /// An id with a `*` in it matches nothing. It would open the channels of others.
    pub fn is_theirs(&self, channel: &str, who: &Identity) -> bool {
        let caller = who.ctx.caller.as_ref();
        let org = caller.and_then(|c| c.org.as_ref());
        let mut pattern = self.pattern.clone();
        for (var, theirs) in PATTERN_VARIABLES.iter().zip([
            caller.map(|c| &c.id),
            org.map(|o| &o.slug),
            org.map(|o| &o.id),
        ]) {
            if pattern.contains(var) {
                match theirs {
                    Some(v) if !v.contains('*') => pattern = pattern.replace(var, v),
                    _ => return false,
                }
            }
        }
        pattern_matches(&pattern, channel)
    }

    /// The more of a name is written out, the more a pattern knows about it.
    pub(crate) fn exactness(&self) -> (bool, usize) {
        (
            !fill_variables(&self.pattern, "*").contains('*'),
            fill_variables(&self.pattern, "")
                .chars()
                .filter(|c| *c != '*')
                .count(),
        )
    }
}

/// Whether a rule lets someone do this. A policy that cannot be decided says no.
pub fn rule_allows(
    app: &App,
    rule: &Rule,
    action: Action,
    channel: &str,
    who: &Identity,
    input: &Value,
) -> bool {
    if who.service() {
        return true;
    }
    if !rule.is_theirs(channel, who) {
        return false;
    }
    let cond = &rule.conds[action as usize];
    let mut ctx = who.policy();
    ctx["record"] = json!({"channel": channel, "segments": channel.split(':').collect::<Vec<_>>()});
    ctx["input"] = input.clone();
    cond.evaluate(&ctx, &app.catalog().policies).unwrap_or_else(|error| {
tracing::warn!(pattern = rule.pattern, %error, "a channel's policy could not be decided");
false
})
}
