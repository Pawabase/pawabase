//! Two fields of the same row: `$record.starts_at` and `$record.ends_at`.

use super::{Field, Where};
use crate::policy::{Kind, Op, PolicyError, wrong};

fn is_number(kind: &Kind) -> bool {
    matches!(kind, Kind::Int | Kind::Number)
}

fn is_time(kind: &Kind) -> bool {
    matches!(kind, Kind::Time | Kind::Date)
}

pub(super) fn compare(op: Op, left: &Field, right: &Field) -> Result<Where, PolicyError> {
    // Whether Postgres can compare them as they are. Others are compared as text, or not at all.
    let alike = left.ty == right.ty
        || is_number(&left.kind) && is_number(&right.kind)
        || is_time(&left.kind) && is_time(&right.kind);
    Ok(Where::If(match op {
        Op::Eq | Op::Ne => {
            let (left, right) = if alike {
                (left.sql.clone(), right.sql.clone())
            } else {
                (left.text()?, right.text()?)
            };
            if op == Op::Eq {
                format!("{left} = {right}")
            } else {
                format!("{left} IS DISTINCT FROM {right}")
            }
        }
        Op::Gt => ordered(">", alike, left, right)?,
        Op::Gte => ordered(">=", alike, left, right)?,
        Op::Lt => ordered("<", alike, left, right)?,
        Op::Lte => ordered("<=", alike, left, right)?,
        Op::Contains => match &left.kind {
            Kind::List(_) => format!("{} = ANY({}::text[])", right.text()?, left.sql),
            _ => format!("strpos({}, {}) > 0", left.text()?, right.text()?),
        },
        _ => return wrong("cannot compare two fields this way"),
    }))
}

fn ordered(sign: &str, alike: bool, left: &Field, right: &Field) -> Result<String, PolicyError> {
    let has_order = left.kind == Kind::Text || is_number(&left.kind) || is_time(&left.kind);
    if !alike || !has_order {
        return wrong("these two fields have no order between them");
    }
    // Letter by letter, whatever language the database is in.
    let collate = if left.kind == Kind::Text {
        " COLLATE \"C\""
    } else {
        ""
    };
    Ok(format!("{}{collate} {sign} {}", left.sql, right.sql))
}
