//! Channel rules: who may subscribe, publish, be present and read what was said, by the channel's name.
//!
//! In a rule's policies `$record.channel` is the channel's name, `$record.segments` its parts between colons, and `$input` what is published.

use std::sync::{Arc, LazyLock};
use deadpool_postgres::GenericClient;
use kernel::{App, Error, Result, policy::Cond};
use regex::Regex;
use serde::Serialize;
use serde_json::{Value, json};
use crate::who::Who;

pub const KEEP: i32 = 50;
pub const KEEP_SECONDS: i32 = 86_400;
pub const MOST_KEPT: i32 = 1_000;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action { Subscribe, Publish, Presence, History }
#[derive(Clone, Debug, Serialize)]
pub struct Rule {
    pub pattern: String, pub subscribe: Value, pub publish: Value, pub presence: Option<Value>, pub history: Option<Value>,
    /// How many messages are kept, and for how long.
    pub keep: i32, pub keep_seconds: i32, pub description: String,
    #[serde(skip)] conds: [Cond; 4],
}
impl Rule {
    pub fn new(pattern: String, subscribe: Value, publish: Value, presence: Option<Value>, history: Option<Value>, keep: i32, keep_seconds: i32, description: String) -> Result<Self> {
        let first = Cond::read(&subscribe)?;
        let or_first = |given: &Option<Value>| given.as_ref().map_or_else(|| Ok(first.clone()), Cond::read);
        let conds = [first.clone(), Cond::read(&publish)?, or_first(&presence)?, or_first(&history)?];
        Ok(Self { pattern, subscribe, publish, presence, history, keep, keep_seconds, description, conds })
    }
    fn matches(&self, channel: &str) -> bool { matches(&self.pattern, channel) }
    /// The more of a name is written out, the more a pattern knows about it.
    fn exactness(&self) -> (bool, usize) { (!self.pattern.contains('*'), self.pattern.chars().filter(|c| *c != '*').count()) }
}
/// `*` stands for anything, also nothing.
fn matches(pattern: &str, name: &str) -> bool {
    let mut parts = pattern.split('*');
    let Some(mut rest) = name.strip_prefix(parts.next().unwrap_or_default()) else { return false };
    let mut parts: Vec<&str> = parts.collect();
    let Some(last) = parts.pop() else { return rest.is_empty() };
    for part in parts { match rest.find(part) { Some(at) => rest = &rest[at + part.len()..], None => return false } }
    rest.ends_with(last)
}

static CHANNEL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9][A-Za-z0-9:_.@=+\-]{0,199}$").expect("a pattern"));
static EVENT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9][A-Za-z0-9:_.\-]{0,99}$").expect("a pattern"));
static PATTERN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9*][A-Za-z0-9:_.@=+\-*]{0,199}$").expect("a pattern"));
pub fn check_channel(name: &str) -> Result<()> { if CHANNEL.is_match(name) { Ok(()) } else { Err(Error::invalid("A channel's name is letters, numbers and : _ . @ = + -, 200 at most.").code("bad_request")) } }
pub fn check_event(name: &str) -> Result<()> { if EVENT.is_match(name) { Ok(()) } else { Err(Error::invalid("An event's name is letters, numbers and : _ . -, 100 at most.").code("bad_request")) } }
pub fn check_pattern(pattern: &str) -> Result<()> {
    if !PATTERN.is_match(pattern) || pattern.matches('*').count() > 5 { return Err(Error::invalid("A pattern is a channel's name, with * for any part of it.")); }
    if pattern.starts_with(crate::changes::PREFIX) { return Err(Error::invalid("Who hears a table's changes is decided by the table's own policies.")); }
    Ok(())
}

#[derive(Default)]
pub struct Rules(Vec<Arc<Rule>>);
impl Rules {
    pub async fn load(client: &impl GenericClient) -> Result<Self> {
        let rows = client.query("SELECT pattern, subscribe, publish, presence, history, keep, keep_seconds, description FROM realtime.channels", &[]).await?;
        let mut rules: Vec<Arc<Rule>> = rows.iter().filter_map(|r| {
            let pattern: String = r.get(0);
            // one that cannot be read allows nothing: it still stands for its channels
            Some(Arc::new(Rule::new(pattern.clone(), r.get(1), r.get(2), r.get(3), r.get(4), r.get(5), r.get(6), r.get(7)).or_else(|error| {
                tracing::error!(pattern, %error, "a channel's rule cannot be read");
                Rule::new(pattern, json!(false), json!(false), None, None, 0, KEEP_SECONDS, String::new())
            }).ok()?))
        }).collect();
        rules.sort_by(|a, b| b.exactness().cmp(&a.exactness()).then_with(|| a.pattern.cmp(&b.pattern)));
        Ok(Self(rules))
    }
    /// The rule for a channel. Without one, `private:` channels are for whoever is signed in and all others for nobody but servers.
    pub fn of(&self, channel: &str) -> Arc<Rule> {
        static PRIVATE: LazyLock<Arc<Rule>> = LazyLock::new(|| plain("private:*", "authenticated"));
        static CLOSED: LazyLock<Arc<Rule>> = LazyLock::new(|| plain("*", "service"));
        fn plain(pattern: &str, who: &str) -> Arc<Rule> { Arc::new(Rule::new(pattern.into(), json!(who), json!(who), None, None, KEEP, KEEP_SECONDS, String::new()).expect("a policy")) }
        self.0.iter().find(|r| r.matches(channel)).cloned().unwrap_or_else(|| if channel.starts_with("private:") { PRIVATE.clone() } else { CLOSED.clone() })
    }
}
pub fn allowed(app: &App, rule: &Rule, action: Action, channel: &str, who: &Who, input: &Value) -> bool {
    if who.service() { return true; }
    let cond = &rule.conds[action as usize];
    let mut ctx = who.policy();
    ctx["record"] = json!({"channel": channel, "segments": channel.split(':').collect::<Vec<_>>()});
    ctx["input"] = input.clone();
    cond.evaluate(&ctx, &app.catalog().policies).unwrap_or_else(|error| { tracing::warn!(pattern = rule.pattern, %error, "a channel's policy could not be decided"); false })
}
const PARTS: [&str; 4] = ["subscribe", "publish", "presence", "history"];
fn places(pattern: &str) -> Vec<String> { PARTS.iter().map(|part| format!("realtime:{pattern}.{part}")).collect() }
impl Rule {
    /// The policies it names must exist, and not name each other in a circle.
    pub fn check(&self, app: &App) -> Result<()> { let catalog = app.catalog(); for cond in &self.conds { cond.fields(&catalog.policies)?; } Ok(()) }
    /// Writes down which policies it uses, so that none of them is deleted.
    pub async fn write_uses(&self, client: &impl GenericClient) -> Result<()> {
        forget_uses(client, &self.pattern).await?;
        let own = [true, true, self.presence.is_some(), self.history.is_some()];
        for ((place, cond), _) in places(&self.pattern).iter().zip(&self.conds).zip(own).filter(|(_, own)| *own) {
            for policy in cond.policies() { client.execute("INSERT INTO pb.policy_uses (place, policy) VALUES ($1, $2) ON CONFLICT DO NOTHING", &[place, &policy]).await?; }
        }
        Ok(())
    }
}
pub async fn forget_uses(client: &impl GenericClient, pattern: &str) -> Result<()> { client.execute("DELETE FROM pb.policy_uses WHERE place = ANY($1)", &[&places(pattern)]).await?; Ok(()) }

#[cfg(test)]
mod tests {
    use super::matches;
    #[test]
    fn patterns() {
        for (pattern, name, yes) in [("room:*", "room:1", true), ("room:*", "room:", true), ("room:*", "xroom:1", false), ("room", "room", true), ("room", "room:1", false), ("*", "any", true),
            ("a:*:b", "a:1:b", true), ("a:*:b", "a:b", false), ("a:*:b", "a:1:b:c", false), ("*:x", "1:x", true), ("a*a", "a", false)] { assert_eq!(matches(pattern, name), yes, "{pattern} {name}"); }
    }
}
