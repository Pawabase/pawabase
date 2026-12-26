//! The two sides of a comparison: whether they can be compared at all.

use regex::Regex;
use serde_json::Value;

use crate::policy::{Cond, Op, Operand, PolicyError, wrong};

/// What a path may start with, besides `$now`.
const ROOTS: [&str; 6] = [
    "auth",
    "credential",
    "record",
    "input",
    "request",
    "settings",
];

/// `[left, right]`, once it is something that can be compared this way.
pub(super) fn sides(
    op: Op,
    argument: &Value,
    here: &str,
) -> Result<(Operand, Operand), PolicyError> {
    let Some([left, right]) = argument.as_array().map(Vec::as_slice) else {
        return wrong(format!("{here}: expected [left, right]"));
    };
    let (left, right) = (Operand::read(left), Operand::read(right));
    for side in [&left, &right] {
        if let Operand::Path(path) = side
            && (!ROOTS.contains(&path[0].as_str())
                || path.len() < 2
                || path.iter().any(String::is_empty))
        {
            return wrong(format!(
                "{here}: ${} is not something a policy knows; use $auth, $record, $input, \
                $request, $settings or $now",
                path.join(".")
            ));
        }
    }
    if op == Op::Matches {
        // Never from a request: a pattern can be written to take forever, or to fit everything.
        let Operand::Literal(Value::String(pattern)) = &right else {
            return wrong(format!("{here}: the pattern must be written out"));
        };
        if let Err(error) = Regex::new(pattern) {
            return wrong(format!("{here}: not a pattern: {error}"));
        }
    }
    if op == Op::In && matches!(&right, Operand::Literal(value) if !value.is_array()) {
        return wrong(format!("{here}: expected a list on the right"));
    }
    if op == Op::Grants && left.is_record() {
        return wrong(format!("{here}: what is held must come from $auth"));
    }
    if left.is_record() && right.is_record() && matches!(op, Op::In | Op::StartsWith | Op::EndsWith)
    {
        return wrong(format!("{here}: cannot compare two fields this way"));
    }
    Ok((left, right))
}

/// `not_in` is more than the opposite of `in`: what is not known must not let anyone through.
pub(super) fn not_in(left: Operand, right: Operand) -> Cond {
    let mut all = Vec::new();
    // Something not known about the caller is not "not in the list".
    if matches!(left, Operand::Path(_)) && !left.is_record() {
        all.push(Cond::Exists(left.clone()));
    }
    // Nor is anything "not in" what is no list; an empty field is an empty list.
    if right.is_record() {
        all.push(Cond::Any(vec![
            Cond::Not(Box::new(Cond::Exists(right.clone()))),
            Cond::Listed(right.clone()),
        ]));
    } else if !right.is_null_literal() {
        all.push(Cond::Listed(right.clone()));
    }
    all.push(Cond::Not(Box::new(Cond::Test(Op::In, left, right))));
    if all.len() == 1 {
        all.remove(0)
    } else {
        Cond::All(all)
    }
}
