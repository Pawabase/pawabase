//! Which names channels, events and patterns can have.

use std::sync::LazyLock;

use kernel::{Error, Result};
use regex::Regex;

use crate::{channels::pattern::fill_variables, tables::visible::TABLE_CHANNEL_PREFIX};

/// A channel's name.
static CHANNEL_NAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[A-Za-z0-9][A-Za-z0-9:_.@=+\-]{0,199}$").expect("a pattern"));

/// An event's name.
static EVENT_NAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[A-Za-z0-9][A-Za-z0-9:_.\-]{0,99}$").expect("a pattern"));

/// A pattern, after its variables were filled in.
static PATTERN_NAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[A-Za-z0-9*][A-Za-z0-9:_.@=+\-*]{0,199}$").expect("a pattern"));

/// Refuses a name no channel can have.
pub fn check_channel(name: &str) -> Result<()> {
    if CHANNEL_NAME.is_match(name) {
        Ok(())
    } else {
        Err(
            Error::invalid("A channel's name is letters, numbers and : _ . @ = + -, 200 at most.")
                .code("bad_request"),
        )
    }
}

/// Refuses a name no event can have.
pub fn check_event(name: &str) -> Result<()> {
    if EVENT_NAME.is_match(name) {
        Ok(())
    } else {
        Err(
            Error::invalid("An event's name is letters, numbers and : _ . -, 100 at most.")
                .code("bad_request"),
        )
    }
}

/// Refuses a pattern that is not one, or that is about a table's channel.
pub fn check_pattern(pattern: &str) -> Result<()> {
    let plain = fill_variables(pattern, "x");
    if !PATTERN_NAME.is_match(&plain) || pattern.matches('*').count() > 5 {
        return Err(Error::invalid(
            "A pattern is a channel's name, with * for any part of it.",
        ));
    }
    if pattern.starts_with(TABLE_CHANNEL_PREFIX) {
        return Err(Error::invalid(
            "Who hears a table's changes is decided by the table's own policies.",
        ));
    }
    Ok(())
}
