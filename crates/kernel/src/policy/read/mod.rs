//! Reading a policy as it is stored, and saying what is wrong with one that cannot be.
//!
//! Whatever a policy could get wrong is refused here, when it is saved, with the place in it
//! (`policy.all[1].eq`). Later on only a missing field or a missing policy can still go wrong.

mod sides;

use serde_json::{Value, json};

use super::{Cond, DEEPEST, Op, Operand, PolicyError, wrong};
use sides::{not_in, sides};

impl Operand {
    fn read(value: &Value) -> Self {
        match value {
            Value::String(text) if text.starts_with("$$") => {
                Self::Literal(Value::String(text[1..].into()))
            }
            Value::String(text) if text == "$now" => Self::Now,
            Value::String(text) if text.starts_with('$') => {
                Self::Path(text[1..].split('.').map(str::to_owned).collect())
            }
            other => Self::Literal(other.clone()),
        }
    }
}

fn path(root: &str, name: impl Into<String>) -> Operand {
    Operand::Path(vec![root.into(), name.into()])
}

fn auth(name: &str) -> Operand {
    path("auth", name)
}

fn has_org() -> Cond {
    Cond::Exists(auth("org_id"))
}

fn signed_in(yes: bool) -> Cond {
    Cond::Test(Op::Eq, auth("authenticated"), Operand::Literal(json!(yes)))
}

fn owner(column: &str) -> Cond {
    Cond::All(vec![
        signed_in(true),
        Cond::Test(Op::Eq, path("record", column), auth("user_id")),
    ])
}

/// One test of the same thing for each word.
fn each(op: Op, left: Operand, words: Vec<Value>) -> impl Iterator<Item = Cond> {
    words
        .into_iter()
        .map(move |word| Cond::Test(op, left.clone(), Operand::Literal(word)))
}

/// A policy's name by itself.
fn by_name(name: &str) -> Cond {
    match name {
        "public" => Cond::Const(true),
        "authenticated" => signed_in(true),
        "owner" => owner("owner_id"),
        // A secret key goes past policies and never gets this far.
        "service" => Cond::Const(false),
        other => Cond::Policy(other.to_owned()),
    }
}

/// One name or a list of names, always as a list.
fn words(argument: &Value, here: &str) -> Result<Vec<Value>, PolicyError> {
    let list = match argument {
        Value::Array(list) => list.clone(),
        one => vec![one.clone()],
    };
    let is_word = |value: &Value| value.as_str().is_some_and(|text| !text.is_empty());
    if list.is_empty() || !list.iter().all(is_word) {
        return wrong(format!("{here}: expected a name or a list of names"));
    }
    Ok(list)
}

/// A field's name, or `true` for the usual one.
fn column(argument: &Value, usual: &str, here: &str) -> Result<String, PolicyError> {
    match argument {
        Value::String(name) => Ok(name.clone()),
        Value::Bool(true) => Ok(usual.into()),
        _ => wrong(format!("{here}: expected a field's name, or true")),
    }
}

fn flag(argument: &Value, here: &str) -> Result<bool, PolicyError> {
    argument
        .as_bool()
        .ok_or_else(|| PolicyError(format!("{here}: expected true or false")))
}

impl Cond {
    /// Reads a policy as it is stored: `true`, a name, or an object with one key.
    pub fn read(value: &Value) -> Result<Self, PolicyError> {
        Self::read_at(value, "policy", 0)
    }

    /// `at` is where in the policy this is, for messages.
    fn read_at(value: &Value, at: &str, depth: usize) -> Result<Self, PolicyError> {
        if depth > DEEPEST {
            return wrong(format!("{at}: nested too deeply"));
        }
        let object = match value {
            Value::Bool(yes) => return Ok(Self::Const(*yes)),
            Value::String(name) => return Ok(by_name(name)),
            Value::Object(map) if map.len() == 1 => map,
            _ => {
                return wrong(format!(
                    "{at}: a condition is true, false, a policy's name, or an object with one key"
                ));
            }
        };
        let (key, argument) = object.iter().next().expect("one key");
        let here = format!("{at}.{key}");
        Ok(match key.as_str() {
            "all" => Self::All(Self::children(argument, &here, depth)?),
            "any" => Self::Any(Self::children(argument, &here, depth)?),
            "not" => Self::Not(Box::new(Self::read_at(argument, &here, depth + 1)?)),
            "policy" => match argument.as_str() {
                Some(name) => Self::read_at(&json!(name), &here, depth + 1)?,
                None => return wrong(format!("{here}: expected a policy's name")),
            },
            "exists" => Self::Exists(Operand::read(argument)),
            "truthy" => Self::Truthy(Operand::read(argument)),
            "empty" => Self::Not(Box::new(Self::Truthy(Operand::read(argument)))),
            "authenticated" => signed_in(flag(argument, &here)?),
            "service" => Self::Test(
                Op::Eq,
                path("credential", "is_service"),
                Operand::Literal(json!(flag(argument, &here)?)),
            ),
            // Any one of the roles or teams is enough; permissions are all needed.
            "role" => {
                Self::Any(each(Op::Contains, auth("roles"), words(argument, &here)?).collect())
            }
            "team" => {
                Self::Any(each(Op::Contains, auth("org_teams"), words(argument, &here)?).collect())
            }
            "permission" => {
                Self::All(each(Op::Grants, auth("permissions"), words(argument, &here)?).collect())
            }
            "org_role" => Self::All(vec![
                has_org(),
                Self::Test(
                    Op::In,
                    auth("org_role"),
                    Operand::Literal(Value::Array(words(argument, &here)?)),
                ),
            ]),
            "org_permission" => {
                let mut all = vec![has_org()];
                all.extend(each(
                    Op::Grants,
                    auth("org_permissions"),
                    words(argument, &here)?,
                ));
                Self::All(all)
            }
            "kind" => Self::Test(Op::Eq, auth("kind"), Operand::Literal(argument.clone())),
            "aal" => Self::Test(Op::Eq, auth("aal"), Operand::Literal(argument.clone())),
            "owner" => owner(&column(argument, "owner_id", &here)?),
            "org" => Self::All(vec![
                has_org(),
                Self::Test(
                    Op::Eq,
                    path("record", column(argument, "org_id", &here)?),
                    auth("org_id"),
                ),
            ]),
            "eq" => Self::test(Op::Eq, argument, &here)?,
            "ne" => Self::test(Op::Ne, argument, &here)?,
            "gt" => Self::test(Op::Gt, argument, &here)?,
            "gte" => Self::test(Op::Gte, argument, &here)?,
            "lt" => Self::test(Op::Lt, argument, &here)?,
            "lte" => Self::test(Op::Lte, argument, &here)?,
            "in" => Self::test(Op::In, argument, &here)?,
            "not_in" => {
                let (left, right) = sides(Op::In, argument, &here)?;
                not_in(left, right)
            }
            "contains" => Self::test(Op::Contains, argument, &here)?,
            "starts_with" => Self::test(Op::StartsWith, argument, &here)?,
            "ends_with" => Self::test(Op::EndsWith, argument, &here)?,
            "matches" => Self::test(Op::Matches, argument, &here)?,
            "grants" => Self::test(Op::Grants, argument, &here)?,
            other => {
                return wrong(format!("{at}: there is no condition called \"{other}\""));
            }
        })
    }

    fn children(argument: &Value, here: &str, depth: usize) -> Result<Vec<Self>, PolicyError> {
        let Value::Array(list) = argument else {
            return wrong(format!("{here}: expected a list of conditions"));
        };
        list.iter()
            .enumerate()
            .map(|(index, child)| Self::read_at(child, &format!("{here}[{index}]"), depth + 1))
            .collect()
    }

    fn test(op: Op, argument: &Value, here: &str) -> Result<Self, PolicyError> {
        let (left, right) = sides(op, argument, here)?;
        Ok(Self::Test(op, left, right))
    }
}
