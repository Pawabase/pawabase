//! Studio's settings for channels: what holds where no rule of its own does.

use kernel::{App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::channels::{
    names::check_pattern,
    rule::{DEFAULT_KEEP, DEFAULT_KEEP_SECONDS, MOST_KEPT, Rule},
};

/// The settings as Studio saves them.
#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Defaults {
    pub default_policy: Option<Value>,
    pub allow_client_publish: Option<bool>,
    pub channels: Vec<ListedChannel>,
}

/// A channel named in the settings.
#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct ListedChannel {
    pub pattern: String,
    pub subscribe: Option<Value>,
    pub publish: Option<Value>,
    pub presence: Option<bool>,
    pub history: Option<i32>,
}

impl Defaults {
    /// Its rules, and the one for every other channel. Without a choice that is whoever is
    /// signed in.
    pub fn rules(&self) -> Result<(Vec<Rule>, Rule)> {
        let usual = self
            .default_policy
            .clone()
            .filter(|p| !p.is_null())
            .unwrap_or_else(|| json!("authenticated"));
        let or = |p: &Option<Value>| {
            p.clone()
                .filter(|p| !p.is_null())
                .unwrap_or_else(|| usual.clone())
        };
        let listed = self
            .channels
            .iter()
            .map(|l| {
                check_pattern(&l.pattern)?;
                Rule::new(
                    l.pattern.clone(),
                    or(&l.subscribe),
                    or(&l.publish),
                    (l.presence == Some(false)).then(|| json!(false)),
                    None,
                    l.history.unwrap_or(DEFAULT_KEEP).clamp(0, MOST_KEPT),
                    DEFAULT_KEEP_SECONDS,
                    String::new(),
                )
            })
            .collect::<Result<_>>()?;
        Ok((
            listed,
            Rule::new(
                "*".into(),
                usual.clone(),
                usual.clone(),
                None,
                None,
                DEFAULT_KEEP,
                DEFAULT_KEEP_SECONDS,
                String::new(),
            )?,
        ))
    }
}

/// Whether these settings can be used, before they are saved.
pub fn check_defaults(app: &App, value: &Value) -> Result<()> {
    let d: Defaults = serde_json::from_value(value.clone())
        .map_err(|e| Error::invalid(format!("These channel settings cannot be used: {e}.")))?;
    let (listed, rest) = d.rules()?;
    for rule in listed.iter().chain([&rest]) {
        rule.check(app)?;
    }
    Ok(())
}
