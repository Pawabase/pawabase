//! What a limited key may do: never more than whoever it stands for, and only what it names.

use std::collections::BTreeSet;

use crate::auth::service::unprocessable;
use crate::engine::Result;

/// Whether one permission includes another: `orders:*` includes `orders:read`, `*` everything.
fn covers(wide: &str, one: &str) -> bool {
    wide == one
        || wide.strip_suffix('*').is_some_and(|start| {
            start.is_empty() || start.ends_with([':', '.']) && one.starts_with(start)
        })
}

/// What is left of `held` within `scopes`. No scopes limit nothing.
pub fn narrow(held: &[String], scopes: &[String]) -> Vec<String> {
    if scopes.is_empty() {
        return held.to_vec();
    }
    let mut left = BTreeSet::new();
    for have in held {
        for scope in scopes {
            if covers(scope, have) {
                left.insert(have.clone());
            } else if covers(have, scope) {
                left.insert(scope.clone());
            }
        }
    }
    left.into_iter().collect()
}

/// A list of permissions as it is kept: sorted, without doubles.
pub fn permissions(given: &[String]) -> Result<Vec<String>> {
    let all: BTreeSet<String> = given.iter().map(|p| p.trim().to_owned()).collect();
    if all.len() > 200
        || all
            .iter()
            .any(|p| p.is_empty() || p.len() > 100 || !p.bytes().all(|b| b.is_ascii_graphic()))
    {
        return Err(unprocessable("At most 200 permissions, each a word like orders:read."));
    }
    Ok(all.into_iter().collect())
}

#[cfg(test)]
mod tests {
    use super::narrow;

    #[test]
    fn a_key_never_widens() {
        let of = |held: &[&str], scopes: &[&str]| {
            let own = |all: &[&str]| all.iter().map(|s| (*s).to_owned()).collect::<Vec<_>>();
            narrow(&own(held), &own(scopes)).join(" ")
        };
        assert_eq!(of(&["orders:read", "users:read"], &[]), "orders:read users:read");
        assert_eq!(of(&["orders:read", "users:read"], &["orders:*"]), "orders:read");
        assert_eq!(of(&["orders:*"], &["orders:read", "users:read"]), "orders:read");
        assert_eq!(of(&["*"], &["orders:read"]), "orders:read");
        assert_eq!(of(&["orders:read"], &["orders:write", "ord*"]), "");
        assert_eq!(of(&[], &["*"]), "");
    }
}
