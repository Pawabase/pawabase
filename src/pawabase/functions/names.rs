//! What functions, events and webhooks may be called, and the patterns that stand for several
//! events.

use std::sync::LazyLock;

use crate::engine::{Error, Result};
use regex::Regex;

/// A pattern, made ready when it is first used.
macro_rules! pattern {
    ($name:ident, $text:expr) => {
        static $name: LazyLock<Regex> =
            LazyLock::new(|| Regex::new($text).expect("a pattern of ours"));
    };
}

pattern!(NAME, "^[a-z][a-z0-9_-]{0,62}$");
pattern!(EVENT, r"^[a-zA-Z][a-zA-Z0-9_-]*(\.[a-zA-Z0-9_-]+)*$");
pattern!(EVENTS, r"^[a-zA-Z*][a-zA-Z0-9_*.-]*$");
pattern!(VALUE, "^[A-Za-z_][A-Za-z0-9_]{0,99}$");

/// A function's or an incoming webhook's name. `manage` is our own address.
pub fn name(text: &str) -> Result<()> {
    if NAME.is_match(text) && text != "manage" {
        return Ok(());
    }
    Err(Error::invalid(
        "A name is lower-case letters, digits, - and _, starts with \
             a letter and has at most 63 characters.",
    )
    .code("invalid_name"))
}

/// An event someone sends.
pub fn event(text: &str) -> Result<()> {
    if text.len() <= 128 && EVENT.is_match(text) {
        Ok(())
    } else {
        Err(Error::invalid("An event is named like \"order.paid\".").code("invalid_event"))
    }
}

/// An event, or a pattern with stars, to wait for.
pub fn events(text: &str) -> Result<()> {
    if text.len() <= 128 && EVENTS.is_match(text) {
        Ok(())
    } else {
        Err(Error::invalid(format!(
            "\"{text}\" is not an event. They look like orders.created or orders.*."
        ))
        .code("invalid_event"))
    }
}

/// The name of a value in `env`.
pub fn value(text: &str) -> Result<()> {
    if text.starts_with("PAWABASE_") {
        return Err(
            Error::invalid("Names that start with PAWABASE_ are ours.").code("invalid_name")
        );
    }
    if VALUE.is_match(text) {
        Ok(())
    } else {
        Err(Error::invalid(format!(
            "\"{text}\" cannot be a value's name: use letters, digits and _."
        ))
        .code("invalid_name"))
    }
}

/// Whether an event is one `pattern` means: a star stands for anything.
pub fn matches(event: &str, pattern: &str) -> bool {
    let mut parts = pattern.split('*');
    let Some(mut rest) = event.strip_prefix(parts.next().unwrap_or_default()) else {
        return false;
    };
    let Some(last) = parts.next_back() else {
        return rest.is_empty();
    };
    for part in parts {
        match rest.find(part) {
            Some(at) => rest = &rest[at + part.len()..],
            None => return false,
        }
    }
    rest.ends_with(last)
}

#[cfg(test)]
mod tests {
    #[test]
    fn stars_stand_for_anything() {
        for (event, pattern, yes) in [
            ("orders.created", "orders.*", true),
            ("orders", "orders.*", false),
            ("orders.created", "orders.created", true),
            ("orders.created2", "orders.created", false),
            ("orders.items.created", "*.created", true),
            ("a.b.c", "a.*.c", true),
            ("a.c", "a.*.c", false),
            ("x", "*", true),
            ("order.paid", "orders.*", false),
            ("aba", "ab*ba", false),
        ] {
            assert_eq!(super::matches(event, pattern), yes, "{event} {pattern}");
        }
    }
}
