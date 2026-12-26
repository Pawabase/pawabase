//! Taking a search apart.

use std::sync::LazyLock;

use regex::Regex;

/// A word, or words in quotes, perhaps after `field:` and perhaps after a minus.
static TERM: LazyLock<Option<Regex>> =
    LazyLock::new(|| Regex::new(r#"(-?)(?:([a-z_]+):)?(?:"([^"]*)"|(\S+))"#).ok());

/// One part of a search.
pub struct Term {
    /// Written with a minus: what fits it is left out.
    pub not: bool,
    /// The field it is about; `None` is a word by itself.
    pub name: Option<String>,
    pub value: String,
}
/// Every part of a search, in its order. Empty ones, such as `status:""`, are left out.
pub fn terms(text: &str) -> Vec<Term> {
    TERM.as_ref()
        .map(|t| {
            t.captures_iter(text)
                .map(|c| Term {
                    not: &c[1] == "-",
                    name: c.get(2).map(|m| m.as_str().to_owned()),
                    value: c
                        .get(3)
                        .or(c.get(4))
                        .map(|m| m.as_str().to_owned())
                        .unwrap_or_default(),
                })
                .filter(|t| !t.value.is_empty())
                .collect()
        })
        .unwrap_or_default()
}
