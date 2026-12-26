//! Why mail did not arrive, in a few words Studio can count.
//!
//! Mail servers explain themselves in free text. The first pattern that fits decides; the order
//! matters, because a text about a rejected sender often holds a code that also means "unknown
//! address".

use std::sync::LazyLock;

use regex::Regex;

/// The keys Studio has words for, each with what mail servers say in that case. Upper and lower
/// case are the same.
static REASONS: LazyLock<Vec<(&str, Regex)>> = LazyLock::new(|| {
    [
        ("allowance", r"quota_?exceeded|plan allows|no credit"),
        (
            "login",
            concat!(
                r"authentication|\b535\b|\b530\b|invalid api key|",
                r"not accept the api key|unauthori[sz]ed|\b401\b"
            ),
        ),
        (
            "sender",
            concat!(
                r"domain (is )?not verified|sender (address )?(rejected|not)|unverified|",
                r"not allowed to send|address to send from|spf|dkim|dmarc"
            ),
        ),
        (
            "full",
            concat!(
                r"mailbox (is )?full|over ?quota|\b5\.2\.2\b|\b552\b|",
                r"insufficient storage"
            ),
        ),
        (
            "unknown",
            concat!(
                r"no such (user|mailbox)|",
                r"(user|mailbox|recipient|address) .*",
                r"(unknown|not found|unavailable|does not exist|rejected)|",
                r"unknown user|\b5\.1\.[0-3]\b|\b550\b"
            ),
        ),
        (
            "spam",
            r"spam|blacklist|blocklist|blocked|reputation|\b5\.7\.\d",
        ),
        (
            "rate",
            r"rate limit|sending limit|too many|\b429\b|throttl|\b421\b",
        ),
        (
            "unreachable",
            concat!(
                r"connect|timed? ?out|refused|unreachable|reached|resolve|",
                r"name or service|lookup|interrupted"
            ),
        ),
        ("template", r"template|undefined"),
    ]
    .into_iter()
    .filter_map(|(key, pattern)| Some((key, Regex::new(&format!("(?i){pattern}")).ok()?)))
    .collect()
});

/// The key for one failed message. A complaint comes from a person and has no error text to read.
pub fn reason(status: &str, error: &str) -> &'static str {
    if status == "complained" {
        return "complaint";
    }
    REASONS
        .iter()
        .find(|(_, pattern)| pattern.is_match(error))
        .map_or("other", |(key, _)| key)
}
