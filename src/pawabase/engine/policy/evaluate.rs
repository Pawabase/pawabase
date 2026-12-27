//! Deciding about a record at hand, for example one that is about to be written or was just told
//! to someone listening. `sql` has to decide the same about a row in a table.

use serde_json::Value;

use super::{
    CIRCLE, Cond, DEEPEST, Policies, PolicyError, named,
    values::{compare, truthy},
    writes_null, wrong,
};

impl Cond {
    /// Decides about what is in `context`, the record included (`context.record`).
    ///
    /// # Errors
    ///
    /// When it names a policy that is not there, or policies name each other in a circle. Treat
    /// that as a refusal.
    pub fn evaluate(&self, context: &Value, policies: &Policies) -> Result<bool, PolicyError> {
        self.decide(context, policies, 0)
    }

    fn decide(
        &self,
        context: &Value,
        policies: &Policies,
        depth: usize,
    ) -> Result<bool, PolicyError> {
        if depth > DEEPEST {
            return wrong(CIRCLE);
        }
        Ok(match self {
            Self::Const(yes) => *yes,
            Self::All(list) => {
                for child in list {
                    if !child.decide(context, policies, depth + 1)? {
                        return Ok(false);
                    }
                }
                true
            }
            Self::Any(list) => {
                for child in list {
                    if child.decide(context, policies, depth + 1)? {
                        return Ok(true);
                    }
                }
                false
            }
            Self::Not(inner) => !inner.decide(context, policies, depth + 1)?,
            Self::Test(op, left, right) => compare(
                *op,
                &left.known(context),
                &right.known(context),
                writes_null(*op, left, right),
            ),
            Self::Exists(operand) => !operand.known(context).is_null(),
            Self::Listed(operand) => operand.known(context).is_array(),
            Self::Truthy(operand) => truthy(&operand.known(context)),
            Self::Policy(name) => named(policies, name)?.decide(context, policies, depth + 1)?,
        })
    }
}
