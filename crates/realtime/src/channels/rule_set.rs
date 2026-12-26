//! All rules of a project in memory, the most exact first.

use std::sync::{Arc, LazyLock};

use deadpool_postgres::GenericClient;
use kernel::Result;
use serde_json::json;

use crate::channels::{
    defaults::Defaults,
    rule::{DEFAULT_KEEP, DEFAULT_KEEP_SECONDS, Rule},
};

/// All rules, and the one for every other channel.
#[derive(Default)]
pub struct RuleSet {
    pub(crate) rules: Vec<Arc<Rule>>,
    pub(crate) rest: Option<Arc<Rule>>,
    /// Only servers and functions publish.
    pub(crate) quiet: bool,
}

impl RuleSet {
    /// Reads the rules and the settings.
    ///
    /// A rule that cannot be read allows nothing, and still stands for its channels: a looser
    /// one must not take its place.
    pub async fn load(client: &impl GenericClient) -> Result<Self> {
        let rows = client
            .query(
                "SELECT pattern, subscribe, publish, presence, history, keep, \
                 keep_seconds, description, most, rate, max_bytes FROM realtime.channels",
                &[],
            )
            .await?;
        let mut rules: Vec<Arc<Rule>> = rows
            .iter()
            .filter_map(|r| {
                let pattern: String = r.get(0);
                // one that cannot be read allows nothing: it still stands for its channels
                Some(Arc::new(
                    Rule::new(
                        pattern.clone(),
                        r.get(1),
                        r.get(2),
                        r.get(3),
                        r.get(4),
                        r.get(5),
                        r.get(6),
                        r.get(7),
                    )
                    .map(|rule| rule.limits(r.get(8), r.get(9), r.get(10)))
                    .or_else(|error| {
                        tracing::error!(pattern, %error, "a channel's rule cannot be read");
                        Rule::new(
                            pattern,
                            json!(false),
                            json!(false),
                            None,
                            None,
                            0,
                            DEFAULT_KEEP_SECONDS,
                            String::new(),
                        )
                    })
                    .ok()?,
                ))
            })
            .collect();
        rules.sort_by(|a, b| {
            b.exactness()
                .cmp(&a.exactness())
                .then_with(|| a.pattern.cmp(&b.pattern))
        });
        let given: Defaults = client
            .query_opt("SELECT value FROM pb.settings WHERE name = 'realtime'", &[])
            .await?
            .and_then(|r| serde_json::from_value(r.get(0)).ok())
            .unwrap_or_default();
        let (listed, rest) = given
            .rules()
            .map_err(|error| {
                tracing::error!(
                    %error,
                    "the settings for channels cannot be read: only servers use channels without a \
                     rule"
                )
            })
            .ok()
            .unzip();
        rules.extend(listed.unwrap_or_default().into_iter().map(Arc::new));
        Ok(Self {
            rules,
            rest: rest.map(Arc::new),
            quiet: given.allow_client_publish == Some(false),
        })
    }

    /// The rule someone made for this channel.
    pub fn configured(&self, channel: &str) -> Option<Arc<Rule>> {
        self.rules.iter().find(|r| r.matches(channel)).cloned()
    }

    /// The rule that holds for this channel: its own, else the one from the settings, else a
    /// closed one.
    pub fn of(&self, channel: &str) -> Arc<Rule> {
        static CLOSED: LazyLock<Arc<Rule>> = LazyLock::new(|| {
            Arc::new(
                Rule::new(
                    "*".into(),
                    json!("service"),
                    json!("service"),
                    None,
                    None,
                    DEFAULT_KEEP,
                    DEFAULT_KEEP_SECONDS,
                    String::new(),
                )
                .expect("a policy"),
            )
        });
        self.configured(channel)
            .or_else(|| self.rest.clone())
            .unwrap_or_else(|| CLOSED.clone())
    }

    /// Whether only servers and functions publish.
    pub fn quiet(&self) -> bool {
        self.quiet
    }
}
