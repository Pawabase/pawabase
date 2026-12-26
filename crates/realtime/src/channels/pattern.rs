//! Matching a channel's name against a pattern.
//!
//! A pattern is a name with `*` for any part of it, and it may speak of whoever asks: `inbox:{{
//! auth.user_id }}` is each person's own channel.

/// What a pattern may say of whoever asks: their id, and their organization's name and id.
pub(crate) const PATTERN_VARIABLES: [&str; 3] =
    ["{{ auth.user_id }}", "{{ auth.org }}", "{{ auth.org_id }}"];

/// The pattern with something in the place of its variables.
pub(crate) fn fill_variables(pattern: &str, with: &str) -> String {
    PATTERN_VARIABLES
        .iter()
        .fold(pattern.to_owned(), |p, var| p.replace(var, with))
}

/// `*` stands for anything, also nothing.
pub(crate) fn pattern_matches(pattern: &str, name: &str) -> bool {
    let mut parts = pattern.split('*');
    let Some(mut rest) = name.strip_prefix(parts.next().unwrap_or_default()) else {
        return false;
    };
    let mut parts: Vec<&str> = parts.collect();
    let Some(last) = parts.pop() else {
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
    use super::pattern_matches;
    #[test]
    fn patterns() {
        for (pattern, name, yes) in [
            ("room:*", "room:1", true),
            ("room:*", "room:", true),
            ("room:*", "xroom:1", false),
            ("room", "room", true),
            ("room", "room:1", false),
            ("*", "any", true),
            ("a:*:b", "a:1:b", true),
            ("a:*:b", "a:b", false),
            ("a:*:b", "a:1:b:c", false),
            ("*:x", "1:x", true),
            ("a*a", "a", false),
        ] {
            assert_eq!(pattern_matches(pattern, name), yes, "{pattern} {name}");
        }
    }
}
