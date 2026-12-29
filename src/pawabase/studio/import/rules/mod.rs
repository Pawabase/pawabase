//! Row level security as this server's policies.
//!
//! - `words` and `tree` read SQL as Postgres prints it.
//! - `convert` says the same as a policy, or less.
//! - here: which of a table's policies are about which operation.

mod convert;
#[cfg(test)]
mod tests;
mod tree;
mod words;

use serde::Deserialize;
use serde_json::{Value, json};

pub use convert::Place;
use convert::{Convert, all, any};

/// A row of `pg_policy`, as `source` reads it.
#[derive(Clone, Debug, Deserialize)]
pub struct Policy {
    pub name: String,
    /// `*`, `r`, `a`, `w` or `d`.
    pub command: String,
    /// One that allows; the others only ever take away.
    pub permissive: bool,
    pub roles: Vec<String>,
    pub using: Option<String>,
    pub check: Option<String>,
}

/// What a table's or a bucket's policies come to for one operation.
#[derive(Debug, PartialEq)]
pub struct Rule {
    pub policy: Value,
    /// What could not be said, so that this is stricter than it was.
    pub problems: Vec<String>,
    /// The SQL it was.
    pub source: String,
}

/// Everything found on the way.
#[derive(Default)]
pub struct Found {
    pub owners: Vec<String>,
    pub roles: Vec<String>,
}

/// Who a policy is for.
fn audience(roles: &[String]) -> Value {
    if roles.iter().any(|role| role == "public") {
        return json!(true);
    }
    any(roles
        .iter()
        .map(|role| match role.as_str() {
            "authenticated" => json!({"authenticated": true}),
            "anon" => json!({"authenticated": false}),
            _ => json!(false),
        })
        .collect())
}

/// The rule for one operation: `r`, `a`, `w` or `d`.
pub fn rule(policies: &[Policy], operation: &str, place: Place, found: &mut Found) -> Rule {
    let (mut allow, mut limit) = (Vec::new(), Vec::new());
    let (mut problems, mut source) = (Vec::new(), Vec::new());
    for policy in policies.iter().filter(|p| p.command == "*" || p.command == operation) {
        // a new row is asked for `check`; a changed one for both, before and after
        let asked: Vec<&String> = match operation {
            "a" => policy.check.iter().chain(policy.using.iter()).take(1).collect(),
            "w" => policy.using.iter().chain(policy.check.iter()).collect(),
            _ => policy.using.iter().collect(),
        };
        let mut convert = Convert { place, ..Default::default() };
        let mut parts = vec![audience(&policy.roles)];
        for sql in &asked {
            parts.push(match tree::read(sql) {
                Some(sql) => convert.when(&sql, true),
                None => {
                    convert.problems.push("it uses SQL that is not read here".into());
                    json!(false)
                }
            });
        }
        let mine = all(parts);
        // about another bucket
        if place.bucket.is_some() && mine == json!(false) && convert.problems.is_empty() {
            continue;
        }
        let texts: Vec<&str> = asked.iter().map(|sql| sql.as_str()).collect();
        source.push(format!("{}: {}", policy.name, texts.join(" / ")));
        problems.append(&mut convert.problems);
        found.owners.append(&mut convert.owners);
        found.roles.append(&mut convert.roles);
        if policy.permissive { allow.push(mine) } else { limit.push(mine) }
    }
    let mut parts = vec![any(allow)];
    parts.append(&mut limit);
    // Postgres only lets someone change or delete a row they may also read
    if matches!(operation, "w" | "d") {
        let mut read = rule(policies, "r", place, found);
        parts.push(read.policy);
        read.problems.retain(|problem| !problems.contains(problem));
        problems.append(&mut read.problems);
    }
    Rule { policy: all(parts), problems, source: source.join("\n") }
}
