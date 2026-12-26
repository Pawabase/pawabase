//! Policies: who may do what, as data.
//!
//! ```json
//! {"all": [{"authenticated": true}, {"eq": ["$record.owner_id", "$auth.user_id"]}]}
//! ```
//!
//! A policy is read once into a [`Cond`]. What does not depend on a record is decided here; the
//! rest becomes part of the query ([`Cond::to_sql`]), so Postgres never gives back a row the
//! caller may not see. [`Cond::evaluate`] decides the same thing about a record already at hand.
//! Both must always agree: `tests/policy_agreement.rs` holds them to it, so a change to one is a
//! change to the other.
//!
//! What is missing never matches: an anonymous caller has no `user_id`, and that is not equal to
//! an empty `owner_id`. Only a written `null` finds nulls.
//!
//! | Module     | What it holds                                                    |
//! |------------|------------------------------------------------------------------|
//! | `read`     | From JSON to a [`Cond`], and what is wrong with it               |
//! | `evaluate` | Deciding about a record at hand                                  |
//! | `sql`      | The same decision as a piece of SQL                              |
//! | `values`   | How two values compare: the rules both of them follow            |
//! | `kind`     | How a field's values are written, by its type in Postgres        |
//! | `params`   | Values that travel beside a query                                |

mod evaluate;
mod kind;
mod params;
mod read;
mod sql;
mod values;

use std::{collections::HashMap, fmt};

use serde_json::{Value, json};

pub use kind::Kind;
pub use params::{Param, Params, ident};
pub use sql::{Fields, Where};
pub use values::grants;

/// How deep conditions and policies that name each other may go. A circle is found this way too.
const DEEPEST: usize = 24;
const CIRCLE: &str = "policies that name each other in a circle";

/// What is wrong with a policy, in a sentence for whoever wrote it.
#[derive(Debug, Clone, PartialEq)]
pub struct PolicyError(pub String);

impl fmt::Display for PolicyError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for PolicyError {}

impl From<PolicyError> for crate::Error {
    fn from(error: PolicyError) -> Self {
        crate::Error::invalid(error.0).code("invalid_policy")
    }
}

fn wrong<T>(text: impl Into<String>) -> Result<T, PolicyError> {
    Err(PolicyError(text.into()))
}

/// How two things are compared: `[left, right]` in a policy.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Eq,
    Ne,
    Gt,
    Gte,
    Lt,
    Lte,
    /// The left is one of the right.
    In,
    /// The left, a list or a text, has the right in it.
    Contains,
    StartsWith,
    EndsWith,
    /// The left fits a regular expression.
    Matches,
    /// One of the permissions on the left covers the right. See [`grants`].
    Grants,
}

/// One side of a comparison.
#[derive(Clone, Debug, PartialEq)]
pub enum Operand {
    /// Written in the policy itself. `$$` at its start stands for a real `$`.
    Literal(Value),
    /// `$now`
    Now,
    /// `$auth.user_id`, `$record.owner_id`: where to look, without the `$`.
    Path(Vec<String>),
}

impl Operand {
    fn is_record(&self) -> bool {
        matches!(self, Self::Path(path) if path[0] == "record")
    }

    fn is_null_literal(&self) -> bool {
        matches!(self, Self::Literal(Value::Null))
    }

    /// Its value in `context`; null when there is none.
    fn known(&self, context: &Value) -> Value {
        match self {
            Self::Literal(value) => value.clone(),
            // One moment for the whole request.
            Self::Now => context
                .get("now")
                .cloned()
                .unwrap_or_else(|| json!(chrono::Utc::now().to_rfc3339())),
            Self::Path(path) => lookup(context, path),
        }
    }
}

fn lookup(context: &Value, path: &[String]) -> Value {
    let mut at = context;
    for part in path {
        at = match at {
            Value::Object(map) => map.get(part).unwrap_or(&Value::Null),
            Value::Array(list) => part
                .parse::<usize>()
                .ok()
                .and_then(|index| list.get(index))
                .unwrap_or(&Value::Null),
            _ => return Value::Null,
        };
    }
    at.clone()
}

/// A policy, read. Shorter ways of writing (`owner`, `role`, `org`) have become these already.
#[derive(Clone, Debug, PartialEq)]
pub enum Cond {
    Const(bool),
    All(Vec<Cond>),
    Any(Vec<Cond>),
    Not(Box<Cond>),
    Test(Op, Operand, Operand),
    /// There is a value.
    Exists(Operand),
    /// The value is a list.
    Listed(Operand),
    /// The value is not false, nothing, zero or empty.
    Truthy(Operand),
    /// What another policy says. Looked up when it is used, so it may change on its own.
    Policy(String),
}

/// The names that need no definition.
pub const BUILT_IN: [&str; 4] = ["public", "authenticated", "owner", "service"];

/// The project's policies, by name.
pub type Policies = HashMap<String, Cond>;

/// The policy called `name`. One that is not there is an error and never "yes" or "no".
fn named<'a>(policies: &'a Policies, name: &str) -> Result<&'a Cond, PolicyError> {
    policies
        .get(name)
        .ok_or_else(|| PolicyError(format!("there is no policy called \"{name}\"")))
}

/// Whether a null is written in the policy itself: only such a one finds nulls.
fn writes_null(op: Op, left: &Operand, right: &Operand) -> bool {
    if op == Op::In {
        matches!(right, Operand::Literal(Value::Array(list)) if list.contains(&Value::Null))
    } else {
        left.is_null_literal() || right.is_null_literal()
    }
}

impl Cond {
    /// The record's fields it looks at, following policies it names.
    pub fn fields(&self, policies: &Policies) -> Result<Vec<String>, PolicyError> {
        let mut found = Vec::new();
        self.walk(policies, 0, &mut |operand| {
            if let Operand::Path(path) = operand
                && path[0] == "record"
                && !found.contains(&path[1])
            {
                found.push(path[1].clone());
            }
        })?;
        Ok(found)
    }

    /// The policies it names itself.
    pub fn policies(&self) -> Vec<&str> {
        match self {
            Self::Policy(name) => vec![name],
            Self::All(list) | Self::Any(list) => list.iter().flat_map(Self::policies).collect(),
            Self::Not(inner) => inner.policies(),
            _ => vec![],
        }
    }

    /// Shows `see` every operand in it and in the policies it names.
    fn walk(
        &self,
        policies: &Policies,
        depth: usize,
        see: &mut dyn FnMut(&Operand),
    ) -> Result<(), PolicyError> {
        if depth > DEEPEST {
            return wrong(CIRCLE);
        }
        match self {
            Self::Const(_) => {}
            Self::All(list) | Self::Any(list) => {
                for child in list {
                    child.walk(policies, depth + 1, see)?;
                }
            }
            Self::Not(inner) => inner.walk(policies, depth + 1, see)?,
            Self::Test(_, left, right) => {
                see(left);
                see(right);
            }
            Self::Exists(operand) | Self::Listed(operand) | Self::Truthy(operand) => see(operand),
            Self::Policy(name) => named(policies, name)?.walk(policies, depth + 1, see)?,
        }
        Ok(())
    }
}
