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
    /// Listeners at once, messages a second from one sender, and bytes in one message. 0: no limit of its own.
    pub most: i32, pub rate: i32, pub max_bytes: i32,
    #[serde(skip)] conds: [Cond; 4],
}
impl Rule {
    pub fn new(pattern: String, subscribe: Value, publish: Value, presence: Option<Value>, history: Option<Value>, keep: i32, keep_seconds: i32, description: String) -> Result<Self> {
        let first = Cond::read(&subscribe)?;
        let or_first = |given: &Option<Value>| given.as_ref().map_or_else(|| Ok(first.clone()), Cond::read);
        let conds = [first.clone(), Cond::read(&publish)?, or_first(&presence)?, or_first(&history)?];
        Ok(Self { pattern, subscribe, publish, presence, history, keep, keep_seconds, description, most: 0, rate: 0, max_bytes: 0, conds })
    }
    pub fn limits(mut self, most: i32, rate: i32, max_bytes: i32) -> Self { (self.most, self.rate, self.max_bytes) = (most, rate, max_bytes); self }
    /// `inbox:{{ auth.user_id }}` is each person's own channel. Someone else's is covered by it too, and closed to them.
    fn matches(&self, channel: &str) -> bool { matches(&open(&self.pattern, "*"), channel) }
    pub fn is_theirs(&self, channel: &str, who: &Who) -> bool {
        let caller = who.ctx.caller.as_ref();
        let org = caller.and_then(|c| c.org.as_ref());
        let mut pattern = self.pattern.clone();
        for (var, theirs) in VARS.iter().zip([caller.map(|c| &c.id), org.map(|o| &o.slug), org.map(|o| &o.id)]) {
            if pattern.contains(var) { match theirs { Some(v) if !v.contains('*') => pattern = pattern.replace(var, v), _ => return false } }
        }
        matches(&pattern, channel)
    }
    /// The more of a name is written out, the more a pattern knows about it.
    fn exactness(&self) -> (bool, usize) { (!open(&self.pattern, "*").contains('*'), open(&self.pattern, "").chars().filter(|c| *c != '*').count()) }
}
/// What a pattern may say of whoever asks: their id, and their organization's name and id.
const VARS: [&str; 3] = ["{{ auth.user_id }}", "{{ auth.org }}", "{{ auth.org_id }}"];
fn open(pattern: &str, with: &str) -> String { VARS.iter().fold(pattern.to_owned(), |p, var| p.replace(var, with)) }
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
    let plain = open(pattern, "x");
    if !PATTERN.is_match(&plain) || pattern.matches('*').count() > 5 { return Err(Error::invalid("A pattern is a channel's name, with * for any part of it.")); }
    if pattern.starts_with(crate::changes::PREFIX) { return Err(Error::invalid("Who hears a table's changes is decided by the table's own policies.")); }
    Ok(())
}

/// Studio's settings for channels: what holds where no rule of its own does.
#[derive(Clone, Debug, Default, serde::Deserialize)] #[serde(default)]
pub struct Defaults { pub default_policy: Option<Value>, pub allow_client_publish: Option<bool>, pub channels: Vec<Listed> }
#[derive(Clone, Debug, Default, serde::Deserialize)] #[serde(default)]
pub struct Listed { pub pattern: String, pub subscribe: Option<Value>, pub publish: Option<Value>, pub presence: Option<bool>, pub history: Option<i32> }
impl Defaults {
    /// Its rules, and the one for every other channel. Without a choice that is whoever is signed in.
    pub fn rules(&self) -> Result<(Vec<Rule>, Rule)> {
        let usual = self.default_policy.clone().filter(|p| !p.is_null()).unwrap_or_else(|| json!("authenticated"));
        let or = |p: &Option<Value>| p.clone().filter(|p| !p.is_null()).unwrap_or_else(|| usual.clone());
        let listed = self.channels.iter().map(|l| { check_pattern(&l.pattern)?; Rule::new(l.pattern.clone(), or(&l.subscribe), or(&l.publish), (l.presence == Some(false)).then(|| json!(false)), None, l.history.unwrap_or(KEEP).clamp(0, MOST_KEPT), KEEP_SECONDS, String::new()) }).collect::<Result<_>>()?;
        Ok((listed, Rule::new("*".into(), usual.clone(), usual.clone(), None, None, KEEP, KEEP_SECONDS, String::new())?))
    }
}
/// Whether these settings can be used, before they are saved.
pub fn check_defaults(app: &App, value: &Value) -> Result<()> {
    let d: Defaults = serde_json::from_value(value.clone()).map_err(|e| Error::invalid(format!("These channel settings cannot be used: {e}.")))?;
    let (listed, rest) = d.rules()?;
    for rule in listed.iter().chain([&rest]) { rule.check(app)?; }
    Ok(())
}

#[derive(Default)]
pub struct Rules { rules: Vec<Arc<Rule>>, rest: Option<Arc<Rule>>, /// Only servers and functions publish.
    quiet: bool }
impl Rules {
    pub async fn load(client: &impl GenericClient) -> Result<Self> {
        let rows = client.query("SELECT pattern, subscribe, publish, presence, history, keep, keep_seconds, description, most, rate, max_bytes FROM realtime.channels", &[]).await?;
        let mut rules: Vec<Arc<Rule>> = rows.iter().filter_map(|r| {
            let pattern: String = r.get(0);
            // one that cannot be read allows nothing: it still stands for its channels
            Some(Arc::new(Rule::new(pattern.clone(), r.get(1), r.get(2), r.get(3), r.get(4), r.get(5), r.get(6), r.get(7)).map(|rule| rule.limits(r.get(8), r.get(9), r.get(10))).or_else(|error| {
                tracing::error!(pattern, %error, "a channel's rule cannot be read");
                Rule::new(pattern, json!(false), json!(false), None, None, 0, KEEP_SECONDS, String::new())
            }).ok()?))
        }).collect();
        rules.sort_by(|a, b| b.exactness().cmp(&a.exactness()).then_with(|| a.pattern.cmp(&b.pattern)));
        let given: Defaults = client.query_opt("SELECT value FROM pb.settings WHERE name = 'realtime'", &[]).await?.and_then(|r| serde_json::from_value(r.get(0)).ok()).unwrap_or_default();
        let (listed, rest) = given.rules().map_err(|error| tracing::error!(%error, "the settings for channels cannot be read: only servers use channels without a rule")).ok().unzip();
        rules.extend(listed.unwrap_or_default().into_iter().map(Arc::new));
        Ok(Self { rules, rest: rest.map(Arc::new), quiet: given.allow_client_publish == Some(false) })
    }
    pub fn configured(&self, channel: &str) -> Option<Arc<Rule>> { self.rules.iter().find(|r| r.matches(channel)).cloned() }
    pub fn of(&self, channel: &str) -> Arc<Rule> {
        static CLOSED: LazyLock<Arc<Rule>> = LazyLock::new(|| Arc::new(Rule::new("*".into(), json!("service"), json!("service"), None, None, KEEP, KEEP_SECONDS, String::new()).expect("a policy")));
        self.configured(channel).or_else(|| self.rest.clone()).unwrap_or_else(|| CLOSED.clone())
    }
    pub fn quiet(&self) -> bool { self.quiet }
}
pub fn allowed(app: &App, rule: &Rule, action: Action, channel: &str, who: &Who, input: &Value) -> bool {
    if who.service() { return true; }
    if !rule.is_theirs(channel, who) { return false; }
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
