//! Something known on the left and a field on the right: `$auth.user_id` and `$record.members`.

use serde_json::Value;

use super::{Compiler, Field, Where};
use crate::engine::policy::{
    Kind, Op, PolicyError,
    values::{like, plain},
    wrong,
};

impl Compiler<'_> {
    pub(super) fn known_with_field(
        &mut self,
        op: Op,
        value: &Value,
        field: &Field,
        written_null: bool,
    ) -> Result<Where, PolicyError> {
        match op {
            // The same with the sides changed.
            Op::Eq | Op::Ne => self.field_with_known(op, field, value, written_null),
            Op::Gt => self.field_with_known(Op::Lt, field, value, false),
            Op::Gte => self.field_with_known(Op::Lte, field, value, false),
            Op::Lt => self.field_with_known(Op::Gt, field, value, false),
            Op::Lte => self.field_with_known(Op::Gte, field, value, false),
            // Is what we know one of the field's values?
            Op::In => match field.kind {
                Kind::List(_) => self.field_with_known(Op::Contains, field, value, false),
                Kind::Json if !value.is_null() => {
                    let parts = self.json_list_has(field, value);
                    Ok(Where::If(format!("({})", parts.join(" OR "))))
                }
                _ => Ok(Where::None),
            },
            // Is the field's value one of those we know, or a part of the text we know?
            Op::Contains => {
                if value.is_array() {
                    return self.field_with_known(Op::In, field, value, false);
                }
                let Some(whole) = plain(value) else {
                    return Ok(Where::None);
                };
                let place = self.params.text(whole);
                Ok(Where::If(format!("strpos({place}, {}) > 0", field.text()?)))
            }
            Op::StartsWith | Op::EndsWith => {
                let Some(whole) = plain(value) else {
                    return Ok(Where::None);
                };
                let place = self.params.text(whole);
                let part = field.text()?;
                Ok(Where::If(if op == Op::StartsWith {
                    format!("starts_with({place}, {part})")
                } else {
                    format!("right({place}, length({part})) = {part}")
                }))
            }
            Op::Grants => {
                let Value::Array(held) = value else {
                    return Ok(Where::None);
                };
                let patterns: Vec<String> =
                    held.iter().filter_map(Value::as_str).map(like).collect();
                if patterns.is_empty() {
                    return Ok(Where::None);
                }
                let place = self.params.list(patterns);
                Ok(Where::If(format!("{} LIKE ANY({place})", field.text()?)))
            }
            Op::Matches => wrong("the pattern must be written out"),
        }
    }
}
