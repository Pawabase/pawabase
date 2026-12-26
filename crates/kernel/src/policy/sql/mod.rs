//! A policy as a piece of SQL.
//!
//! What is known before the query (who is asking, what they sent, what the project's values are)
//! is decided here and leaves no trace in it. Only what is about the row itself stays. Often that
//! is nothing at all, and the query need not be run ([`Where::None`]) or needs no condition
//! ([`Where::All`]).
//!
//! `evaluate` decides the same about a record at hand, by the rules in `values`. Where Postgres
//! would see something differently (nulls, numbers as text, the order of words), the SQL here is
//! written so that it does not.

mod field;
mod known_with_field;
mod two_fields;
mod with_known;

use serde_json::Value;

use super::{
    CIRCLE, Cond, DEEPEST, Kind, Op, Operand, Params, Policies, PolicyError, ident, named,
    values::{compare, truthy},
    writes_null, wrong,
};
use field::Field;

/// The fields of a table, as the compiler needs them.
pub trait Fields {
    /// The field's type as Postgres writes it, or nothing when there is no such field.
    fn type_of(&self, field: &str) -> Option<&str>;
}

/// What a policy leaves of a table: every row, none, or those the condition holds for.
#[derive(Clone, Debug, PartialEq)]
pub enum Where {
    All,
    None,
    If(String),
}

impl Where {
    fn of(yes: bool) -> Self {
        if yes { Self::All } else { Self::None }
    }

    /// The opposite when `not` is set.
    fn unless(self, not: bool) -> Self {
        match self {
            Self::If(text) => leaf(text, not),
            Self::All => Self::of(!not),
            Self::None => Self::of(not),
        }
    }
}

/// Nothing known about a row counts as no, so "not" is "is not true": in SQL `NOT null` is null.
fn leaf(text: String, not: bool) -> Where {
    Where::If(if not {
        format!("({text}) IS NOT TRUE")
    } else {
        text
    })
}

/// One side of a condition: known already, or a field of the row.
enum Side {
    Known(Value),
    Field(Field),
}

struct Compiler<'a> {
    context: &'a Value,
    policies: &'a Policies,
    table: &'a dyn Fields,
    /// What the query calls the row.
    alias: &'a str,
    params: &'a mut Params,
}

impl Compiler<'_> {
    fn side(&self, operand: &Operand) -> Result<Side, PolicyError> {
        let Operand::Path(path) = operand else {
            return Ok(Side::Known(operand.known(self.context)));
        };
        if !operand.is_record() {
            return Ok(Side::Known(operand.known(self.context)));
        }
        let name = &path[1];
        let ty = self
            .table
            .type_of(name)
            .ok_or_else(|| PolicyError(format!("there is no field called \"{name}\"")))?;
        let sql = format!("{}.{}", self.alias, ident(name));
        let kind = Kind::of(ty);
        if path.len() == 2 {
            return Ok(Side::Field(Field {
                sql,
                kind,
                ty: ty.into(),
            }));
        }
        if kind != Kind::Json {
            return wrong(format!("\"{name}\" has nothing inside it"));
        }
        // Inside a JSON field. The path is part of the policy, never of a request; still it is
        // written so that nothing in it can end the text it stands in.
        let inside: Vec<String> = path[2..]
            .iter()
            .map(|part| format!("\"{}\"", part.replace('\\', "\\\\").replace('"', "\\\"")))
            .collect();
        let inside = inside.join(",").replace('\'', "''");
        Ok(Side::Field(Field {
            sql: format!("({sql} #> '{{{inside}}}')"),
            kind: Kind::Json,
            ty: "jsonb".into(),
        }))
    }
}

impl Cond {
    /// The same decision as [`Cond::evaluate`], as a piece of SQL about the row called `alias`.
    /// What the SQL needs is added to `params`.
    ///
    /// # Errors
    ///
    /// When it names a policy or a field that is not there, or compares things that cannot be.
    /// Treat that as a refusal.
    pub fn to_sql(
        &self,
        context: &Value,
        policies: &Policies,
        table: &dyn Fields,
        alias: &str,
        params: &mut Params,
    ) -> Result<Where, PolicyError> {
        let mut compiler = Compiler {
            context,
            policies,
            table,
            alias,
            params,
        };
        self.compile(&mut compiler, false, 0)
    }

    /// `not` is whether the opposite is wanted. It is carried down to the single conditions, so
    /// that each can say what the opposite of nothing is.
    fn compile(
        &self,
        compiler: &mut Compiler,
        not: bool,
        depth: usize,
    ) -> Result<Where, PolicyError> {
        if depth > DEEPEST {
            return wrong(CIRCLE);
        }
        Ok(match self {
            Self::Const(yes) => Where::of(*yes != not),
            Self::Not(inner) => inner.compile(compiler, !not, depth + 1)?,
            Self::Policy(name) => {
                named(compiler.policies, name)?.compile(compiler, not, depth + 1)?
            }
            // Under a "not", all becomes any of the opposites.
            Self::All(list) => compile_list(list, !not, compiler, not, depth)?,
            Self::Any(list) => compile_list(list, not, compiler, not, depth)?,
            Self::Exists(operand) => match compiler.side(operand)? {
                Side::Known(value) => Where::of(value.is_null() == not),
                Side::Field(field) => Where::If(field.exists(not)),
            },
            Self::Listed(operand) => match compiler.side(operand)? {
                Side::Known(value) => Where::of(value.is_array() != not),
                Side::Field(field) => match field.kind {
                    Kind::List(_) => leaf(format!("{} IS NOT NULL", field.sql), not),
                    Kind::Json => leaf(format!("jsonb_typeof({}) = 'array'", field.sql), not),
                    _ => Where::of(not),
                },
            },
            Self::Truthy(operand) => match compiler.side(operand)? {
                Side::Known(value) => Where::of(truthy(&value) != not),
                Side::Field(field) => leaf(field.truthy(), not),
            },
            Self::Test(op, left, right) => {
                let written_null = writes_null(*op, left, right);
                compile_test(*op, left, right, written_null, compiler)?.unless(not)
            }
        })
    }
}

/// Conditions joined by AND (`all`) or by OR.
fn compile_list(
    list: &[Cond],
    all: bool,
    compiler: &mut Compiler,
    not: bool,
    depth: usize,
) -> Result<Where, PolicyError> {
    let mut parts = Vec::new();
    let before = compiler.params.0.len();
    for child in list {
        match child.compile(compiler, not, depth + 1)? {
            // It changes nothing.
            Where::All if all => {}
            Where::None if !all => {}
            // It is settled. What the others would have sent goes too: Postgres refuses a value
            // without a place.
            settled @ (Where::All | Where::None) => {
                compiler.params.0.truncate(before);
                return Ok(settled);
            }
            Where::If(text) => parts.push(text),
        }
    }
    Ok(match parts.len() {
        0 => Where::of(all),
        1 => Where::If(parts.remove(0)),
        _ => Where::If(format!(
            "({})",
            parts.join(if all { " AND " } else { " OR " })
        )),
    })
}

fn compile_test(
    op: Op,
    left: &Operand,
    right: &Operand,
    written_null: bool,
    compiler: &mut Compiler,
) -> Result<Where, PolicyError> {
    match (compiler.side(left)?, compiler.side(right)?) {
        (Side::Known(left), Side::Known(right)) => {
            Ok(Where::of(compare(op, &left, &right, written_null)))
        }
        (Side::Field(field), Side::Known(value)) => {
            compiler.field_with_known(op, &field, &value, written_null)
        }
        (Side::Known(value), Side::Field(field)) => {
            compiler.known_with_field(op, &value, &field, written_null)
        }
        (Side::Field(left), Side::Field(right)) => two_fields::compare(op, &left, &right),
    }
}
