//! Policies: who may do what, as data.
//!
//! ```json
//! {"all": [{"authenticated": true}, {"eq": ["$record.owner_id", "$auth.user_id"]}]}
//! ```
//!
//! A policy is read once into a [`Cond`]. What does not depend on a record is decided here; the rest becomes part of the query ([`Cond::to_sql`]), so
//! Postgres never gives back a row the caller may not see. [`Cond::evaluate`] decides the same thing about a record already at hand. Both must always
//! agree: `tests/policy_agreement.rs` holds them to it.
//!
//! What is missing never matches: an anonymous caller has no `user_id`, and that is not equal to an empty `owner_id`. Only a written `null` finds nulls.

use std::{collections::HashMap, fmt::Write as _};
use bytes::BytesMut;
use regex::Regex;
use serde_json::{Value, json};
use tokio_postgres::types::{IsNull, ToSql, Type, to_sql_checked};

const DEEPEST: usize = 24;

#[derive(Debug, Clone, PartialEq)]
pub struct PolicyError(pub String);
impl std::fmt::Display for PolicyError { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str(&self.0) } }
impl std::error::Error for PolicyError {}
impl From<PolicyError> for crate::Error { fn from(e: PolicyError) -> Self { crate::Error::invalid(e.0).code("invalid_policy") } }
fn wrong<T>(text: impl Into<String>) -> Result<T, PolicyError> { Err(PolicyError(text.into())) }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op { Eq, Ne, Gt, Gte, Lt, Lte, In, Contains, StartsWith, EndsWith, Matches, Grants }
#[derive(Clone, Debug, PartialEq)]
pub enum Operand { Literal(Value), Now, Path(Vec<String>) }
impl Operand {
    fn read(value: &Value) -> Self {
        match value {
            Value::String(s) if s.starts_with("$$") => Self::Literal(Value::String(s[1..].into())),
            Value::String(s) if s == "$now" => Self::Now,
            Value::String(s) if s.starts_with('$') => Self::Path(s[1..].split('.').map(str::to_owned).collect()),
            other => Self::Literal(other.clone()),
        }
    }
    fn is_record(&self) -> bool { matches!(self, Self::Path(p) if p[0] == "record") }
    fn known(&self, ctx: &Value) -> Value {
        match self { Self::Literal(v) => v.clone(), // one moment for the whole request
            Self::Now => ctx.get("now").cloned().unwrap_or_else(|| json!(chrono::Utc::now().to_rfc3339())), Self::Path(p) => lookup(ctx, p) }
    }
    fn is_null_literal(&self) -> bool { matches!(self, Self::Literal(Value::Null)) }
}
#[derive(Clone, Debug, PartialEq)]
pub enum Cond { Const(bool), All(Vec<Cond>), Any(Vec<Cond>), Not(Box<Cond>), Test(Op, Operand, Operand), Exists(Operand), Listed(Operand), Truthy(Operand), Policy(String) }

/// The names that need no definition.
pub const BUILT_IN: [&str; 4] = ["public", "authenticated", "owner", "service"];
/// The project's policies, by name.
pub type Policies = HashMap<String, Cond>;

fn lookup(ctx: &Value, path: &[String]) -> Value {
    let mut at = ctx;
    for part in path {
        at = match at {
            Value::Object(map) => map.get(part).unwrap_or(&Value::Null),
            Value::Array(list) => part.parse::<usize>().ok().and_then(|i| list.get(i)).unwrap_or(&Value::Null),
            _ => return Value::Null,
        };
    }
    at.clone()
}
fn many(arg: &Value) -> Vec<Value> { match arg { Value::Array(list) => list.clone(), one => vec![one.clone()] } }
fn auth(name: &str) -> Operand { Operand::Path(vec!["auth".into(), name.into()]) }
fn has_org() -> Cond { Cond::Exists(auth("org_id")) }

impl Cond {
    /// Reads a policy as it is stored: `true`, a name, or an object with one key.
    pub fn read(value: &Value) -> Result<Self, PolicyError> { Self::read_at(value, "policy", 0) }

    fn read_at(value: &Value, at: &str, depth: usize) -> Result<Self, PolicyError> {
        if depth > DEEPEST { return wrong(format!("{at}: nested too deeply")); }
        let object = match value {
            Value::Bool(b) => return Ok(Self::Const(*b)),
            Value::String(name) => return Ok(match name.as_str() {
                "public" => Self::Const(true),
                "authenticated" => Self::signed_in(true),
                "owner" => Self::owner("owner_id"),
                "service" => Self::Const(false), // a secret key never gets this far
                other => Self::Policy(other.to_owned()),
            }),
            Value::Object(map) if map.len() == 1 => map,
            _ => return wrong(format!("{at}: a condition is true, false, a policy's name, or an object with one key")),
        };
        let (key, arg) = object.iter().next().expect("one key");
        let here = format!("{at}.{key}");
        let children = |arg: &Value| -> Result<Vec<Self>, PolicyError> {
            let Value::Array(list) = arg else { return wrong(format!("{here}: expected a list of conditions")) };
            list.iter().enumerate().map(|(i, c)| Self::read_at(c, &format!("{here}[{i}]"), depth + 1)).collect()
        };
        let words = |arg: &Value| -> Result<Vec<Value>, PolicyError> {
            let list = many(arg);
            if list.is_empty() || !list.iter().all(|v| v.as_str().is_some_and(|s| !s.is_empty())) { return wrong(format!("{here}: expected a name or a list of names")); }
            Ok(list)
        };
        let column = |arg: &Value, default: &str| -> Result<String, PolicyError> {
            match arg { Value::String(s) => Ok(s.clone()), Value::Bool(true) => Ok(default.into()), _ => wrong(format!("{here}: expected a field's name, or true")) }
        };
        let flag = |arg: &Value| arg.as_bool().ok_or_else(|| PolicyError(format!("{here}: expected true or false")));
        Ok(match key.as_str() {
            "all" => Self::All(children(arg)?),
            "any" => Self::Any(children(arg)?),
            "not" => Self::Not(Box::new(Self::read_at(arg, &here, depth + 1)?)),
            "policy" => match arg.as_str() { Some(name) => Self::read_at(&json!(name), &here, depth + 1)?, None => return wrong(format!("{here}: expected a policy's name")) },
            "exists" => Self::Exists(Operand::read(arg)),
            "truthy" => Self::Truthy(Operand::read(arg)),
            "empty" => Self::Not(Box::new(Self::Truthy(Operand::read(arg)))),
            "authenticated" => Self::signed_in(flag(arg)?),
            "service" => Self::Test(Op::Eq, Operand::Path(vec!["credential".into(), "is_service".into()]), Operand::Literal(json!(flag(arg)?))),
            "role" => Self::Any(words(arg)?.into_iter().map(|r| Self::Test(Op::Contains, auth("roles"), Operand::Literal(r))).collect()),
            "permission" => Self::All(words(arg)?.into_iter().map(|p| Self::Test(Op::Grants, auth("permissions"), Operand::Literal(p))).collect()),
            "team" => Self::Any(words(arg)?.into_iter().map(|t| Self::Test(Op::Contains, auth("org_teams"), Operand::Literal(t))).collect()),
            "org_role" => Self::All(vec![has_org(), Self::Test(Op::In, auth("org_role"), Operand::Literal(Value::Array(words(arg)?)))]),
            "org_permission" => { let mut all = vec![has_org()]; all.extend(words(arg)?.into_iter().map(|p| Self::Test(Op::Grants, auth("org_permissions"), Operand::Literal(p)))); Self::All(all) }
            "kind" => Self::Test(Op::Eq, auth("kind"), Operand::Literal(arg.clone())),
            "aal" => Self::Test(Op::Eq, auth("aal"), Operand::Literal(arg.clone())),
            "owner" => Self::owner(&column(arg, "owner_id")?),
            "org" => Self::All(vec![has_org(), Self::Test(Op::Eq, Operand::Path(vec!["record".into(), column(arg, "org_id")?]), auth("org_id"))]),
            "eq" | "ne" | "gt" | "gte" | "lt" | "lte" | "in" | "not_in" | "contains" | "starts_with" | "ends_with" | "matches" | "grants" => {
                let Some([left, right]) = arg.as_array().map(Vec::as_slice) else { return wrong(format!("{here}: expected [left, right]")) };
                let (left, right) = (Operand::read(left), Operand::read(right));
                for side in [&left, &right] {
                    if let Operand::Path(p) = side {
                        if !["auth", "credential", "record", "input", "request", "settings"].contains(&p[0].as_str()) || p.len() < 2 || p.iter().any(String::is_empty) {
                            return wrong(format!("{here}: ${} is not something a policy knows; use $auth, $record, $input, $request, $settings or $now", p.join(".")));
                        }
                    }
                }
                let op = match key.as_str() { "eq" => Op::Eq, "ne" => Op::Ne, "gt" => Op::Gt, "gte" => Op::Gte, "lt" => Op::Lt, "lte" => Op::Lte, "in" | "not_in" => Op::In,
                    "contains" => Op::Contains, "starts_with" => Op::StartsWith, "ends_with" => Op::EndsWith, "matches" => Op::Matches, _ => Op::Grants };
                if op == Op::Matches {
                    let Operand::Literal(Value::String(pattern)) = &right else { return wrong(format!("{here}: the pattern must be written out")) };
                    if let Err(e) = Regex::new(pattern) { return wrong(format!("{here}: not a pattern: {e}")); }
                }
                if op == Op::In && matches!(&right, Operand::Literal(v) if !v.is_array()) { return wrong(format!("{here}: expected a list on the right")); }
                if op == Op::Grants && left.is_record() { return wrong(format!("{here}: what is held must come from $auth")); }
                if left.is_record() && right.is_record() && matches!(op, Op::In | Op::StartsWith | Op::EndsWith) { return wrong(format!("{here}: cannot compare two fields this way")); }
                if key != "not_in" { Self::Test(op, left, right) } else {
                    // something not known about the caller is not "not in the list"
                    let mut all = Vec::new();
                    if matches!(left, Operand::Path(_)) && !left.is_record() { all.push(Self::Exists(left.clone())); }
                    // nor is anything "not in" what is no list; an empty field is an empty list
                    if right.is_record() { all.push(Self::Any(vec![Self::Not(Box::new(Self::Exists(right.clone()))), Self::Listed(right.clone())])); }
                    else if !right.is_null_literal() { all.push(Self::Listed(right.clone())); }
                    all.push(Self::Not(Box::new(Self::Test(op, left, right))));
                    if all.len() == 1 { all.remove(0) } else { Self::All(all) }
                }
            }
            other => return wrong(format!("{at}: there is no condition called \"{other}\"")),
        })
    }
    fn signed_in(yes: bool) -> Self { Self::Test(Op::Eq, auth("authenticated"), Operand::Literal(json!(yes))) }
    fn owner(column: &str) -> Self { Self::All(vec![Self::signed_in(true), Self::Test(Op::Eq, Operand::Path(vec!["record".into(), column.into()]), auth("user_id"))]) }

    /// The record's fields it looks at, following policies it names.
    pub fn fields(&self, policies: &Policies) -> Result<Vec<String>, PolicyError> {
        let mut found = Vec::new();
        self.walk(policies, 0, &mut |operand| if let Operand::Path(p) = operand { if p[0] == "record" && !found.contains(&p[1]) { found.push(p[1].clone()); } })?;
        Ok(found)
    }
    fn walk(&self, policies: &Policies, depth: usize, see: &mut dyn FnMut(&Operand)) -> Result<(), PolicyError> {
        if depth > DEEPEST { return wrong("policies that name each other in a circle"); }
        match self {
            Self::Const(_) => {}
            Self::All(list) | Self::Any(list) => for c in list { c.walk(policies, depth + 1, see)? },
            Self::Not(c) => c.walk(policies, depth + 1, see)?,
            Self::Test(_, l, r) => { see(l); see(r); }
            Self::Exists(o) | Self::Listed(o) | Self::Truthy(o) => see(o),
            Self::Policy(name) => policies.get(name).ok_or_else(|| PolicyError(format!("there is no policy called \"{name}\"")))?.walk(policies, depth + 1, see)?,
        }
        Ok(())
    }

    /// The policies it names itself.
    pub fn policies(&self) -> Vec<&str> {
        match self {
            Self::Policy(name) => vec![name],
            Self::All(list) | Self::Any(list) => list.iter().flat_map(Self::policies).collect(),
            Self::Not(c) => c.policies(),
            _ => vec![],
        }
    }

    /// Decides about what is in `ctx`, the record included (`ctx.record`).
    pub fn evaluate(&self, ctx: &Value, policies: &Policies) -> Result<bool, PolicyError> { self.eval(ctx, policies, 0) }
    fn eval(&self, ctx: &Value, policies: &Policies, depth: usize) -> Result<bool, PolicyError> {
        if depth > DEEPEST { return wrong("policies that name each other in a circle"); }
        Ok(match self {
            Self::Const(b) => *b,
            Self::All(list) => { for c in list { if !c.eval(ctx, policies, depth + 1)? { return Ok(false); } } true }
            Self::Any(list) => { for c in list { if c.eval(ctx, policies, depth + 1)? { return Ok(true); } } false }
            Self::Not(c) => !c.eval(ctx, policies, depth + 1)?,
            Self::Test(op, l, r) => compare(*op, &l.known(ctx), &r.known(ctx), writes_null(*op, l, r)),
            Self::Exists(o) => !o.known(ctx).is_null(),
            Self::Listed(o) => o.known(ctx).is_array(),
            Self::Truthy(o) => truthy(&o.known(ctx)),
            Self::Policy(name) => policies.get(name).ok_or_else(|| PolicyError(format!("there is no policy called \"{name}\"")))?.eval(ctx, policies, depth + 1)?,
        })
    }

    /// The same decision as a piece of SQL about the row called `alias`.
    pub fn to_sql(&self, ctx: &Value, policies: &Policies, table: &dyn Fields, alias: &str, params: &mut Params) -> Result<Where, PolicyError> {
        self.sql(&mut Compiler { ctx, policies, table, alias, params }, false, 0)
    }
    fn sql(&self, c: &mut Compiler, not: bool, depth: usize) -> Result<Where, PolicyError> {
        if depth > DEEPEST { return wrong("policies that name each other in a circle"); }
        Ok(match self {
            Self::Const(b) => Where::of(*b != not),
            Self::Not(inner) => inner.sql(c, !not, depth + 1)?,
            Self::Policy(name) => c.policies.get(name).ok_or_else(|| PolicyError(format!("there is no policy called \"{name}\"")))?.sql(c, not, depth + 1)?,
            // under a "not", all becomes any of the opposites
            Self::All(list) | Self::Any(list) => {
                let all = matches!(self, Self::All(_)) != not;
                let mut parts = Vec::new();
                let before = c.params.0.len();
                for child in list {
                    match child.sql(c, not, depth + 1)? {
                        Where::All if all => {}
                        Where::None if !all => {}
                        // it is settled: what the others would have sent goes too
                        settled @ (Where::All | Where::None) => { c.params.0.truncate(before); return Ok(settled); }
                        Where::If(text) => parts.push(text),
                    }
                }
                match parts.len() { 0 => Where::of(all), 1 => Where::If(parts.remove(0)), _ => Where::If(format!("({})", parts.join(if all { " AND " } else { " OR " }))) }
            }
            Self::Exists(o) => match c.side(o)? {
                Side::Known(v, _) => Where::of(v.is_null() == not),
                Side::Field(f) => Where::If(match (&f.kind, not) {
                    (Kind::Json, false) => format!("({0} IS NOT NULL AND {0} <> 'null'::jsonb)", f.sql),
                    (Kind::Json, true) => format!("({0} IS NULL OR {0} = 'null'::jsonb)", f.sql),
                    (_, false) => format!("{} IS NOT NULL", f.sql),
                    (_, true) => format!("{} IS NULL", f.sql),
                }),
            },
            Self::Listed(o) => match c.side(o)? {
                Side::Known(v, _) => Where::of(v.is_array() != not),
                Side::Field(f) => match f.kind {
                    Kind::List(_) => leaf(format!("{} IS NOT NULL", f.sql), not),
                    Kind::Json => leaf(format!("jsonb_typeof({}) = 'array'", f.sql), not),
                    _ => Where::of(not),
                },
            },
            Self::Truthy(o) => match c.side(o)? {
                Side::Known(v, _) => Where::of(truthy(&v) != not),
                Side::Field(f) => leaf(match f.kind {
                    Kind::Bool => f.sql.clone(),
                    Kind::Int | Kind::Number => format!("{} <> 0", f.sql),
                    Kind::Text => format!("{} <> ''", f.sql),
                    Kind::List(_) => format!("cardinality({}) > 0", f.sql),
                    Kind::Json => format!("{} NOT IN ('null'::jsonb, 'false'::jsonb, '0'::jsonb, '\"\"'::jsonb, '[]'::jsonb, '{{}}'::jsonb)", f.sql),
                    _ => format!("{} IS NOT NULL", f.sql),
                }, not),
            },
            Self::Test(op, l, r) => {
                let written_null = writes_null(*op, l, r);
                match (c.side(l)?, c.side(r)?) {
                    (Side::Known(a, _), Side::Known(b, _)) => Where::of(compare(*op, &a, &b, written_null) != not),
                    (Side::Field(f), Side::Known(v, _)) => finish(c.field_known(*op, &f, &v, written_null)?, not),
                    (Side::Known(v, _), Side::Field(f)) => finish(c.known_field(*op, &v, &f, written_null)?, not),
                    (Side::Field(a), Side::Field(b)) => finish(c.field_field(*op, &a, &b)?, not),
                }
            }
        })
    }
}
/// Whether a null is written in the policy itself: only such a one finds nulls.
fn writes_null(op: Op, l: &Operand, r: &Operand) -> bool {
    if op == Op::In { matches!(r, Operand::Literal(Value::Array(list)) if list.contains(&Value::Null)) } else { l.is_null_literal() || r.is_null_literal() }
}
fn finish(part: Where, not: bool) -> Where {
    match part { Where::If(text) => leaf(text, not), Where::All => Where::of(!not), Where::None => Where::of(not) }
}
/// Nothing known about a row counts as no, so "not" is "is not true".
fn leaf(text: String, not: bool) -> Where { Where::If(if not { format!("({text}) IS NOT TRUE") } else { text }) }

/// What a policy leaves of a table: every row, none, or those the condition holds for.
#[derive(Clone, Debug, PartialEq)]
pub enum Where { All, None, If(String) }
impl Where { fn of(yes: bool) -> Self { if yes { Self::All } else { Self::None } } }

/// How a field's values compare.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Kind { Bool, Int, Number, Text, Uuid, Time, Date, Json, List(Box<Kind>), Other }
impl Kind {
    /// From the type's name as Postgres writes it (`format_type`).
    pub fn of(name: &str) -> Self {
        if let Some(inner) = name.strip_suffix("[]") { return Self::List(Box::new(Self::of(inner))); }
        match name.split('(').next().unwrap_or(name).trim() {
            "boolean" => Self::Bool,
            "smallint" | "integer" | "bigint" => Self::Int,
            "numeric" | "real" | "double precision" => Self::Number,
            "text" | "character varying" | "citext" => Self::Text,
            "uuid" => Self::Uuid,
            "date" => Self::Date,
            n if n.starts_with("timestamp") => Self::Time,
            "jsonb" => Self::Json,
            _ => Self::Other,
        }
    }
    /// What someone wrote in an address, as a value of this kind.
    pub fn parse(&self, text: &str) -> Option<String> {
        match self {
            Self::Bool => matches!(text, "true" | "false").then(|| text.to_owned()),
            Self::Int => text.parse::<i64>().ok().map(|n| n.to_string()),
            Self::Uuid => { let low = text.to_ascii_lowercase(); is_uuid(&low).then_some(low) }
            Self::Text | Self::Other | Self::Json | Self::List(_) => (!text.contains('\0')).then(|| text.to_owned()),
            _ => self.write(&json!(text), false),
        }
    }
    /// The value as this kind is written, or nothing when no field of this kind could ever hold it.
    fn write(&self, value: &Value, comparing: bool) -> Option<String> {
        let text = value.as_str();
        match self {
            Self::Bool => value.as_bool().map(|b| b.to_string()),
            Self::Int => match value {
                Value::Number(n) => n.as_i64().map(|n| n.to_string()).or_else(|| n.as_f64().filter(|f| f.fract() == 0.0 && f.abs() < 9e15).map(|f| (f as i64).to_string())),
                Value::String(s) if !comparing => s.parse::<i64>().ok().filter(|n| n.to_string() == *s).map(|n| n.to_string()),
                _ => None,
            },
            Self::Number => match value {
                Value::Number(n) => Some(n.to_string()),
                Value::String(s) if !comparing => s.parse::<f64>().ok().filter(|f| f.is_finite()).map(|_| s.clone()),
                _ => None,
            },
            Self::Text => match value { Value::String(s) => Some(s.clone()), Value::Number(n) if !comparing => Some(n.to_string()), _ => None }.filter(|s| !s.contains('\0')),
            Self::Uuid => text.filter(|s| is_uuid(s)).map(str::to_owned),
            Self::Time => text.and_then(time).map(|t| t.to_rfc3339()),
            Self::Date => text.filter(|s| chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d").is_ok()).map(str::to_owned),
            Self::Json => Some(value.to_string()),
            Self::List(_) => None,
            Self::Other => None,
        }
    }
}
/// As Postgres writes one: another way of writing it is another text everywhere else.
fn is_uuid(s: &str) -> bool { s.len() == 36 && s.bytes().enumerate().all(|(i, b)| if matches!(i, 8 | 13 | 18 | 23) { b == b'-' } else { matches!(b, b'0'..=b'9' | b'a'..=b'f') }) }
fn time(s: &str) -> Option<chrono::DateTime<chrono::Utc>> {
    if let Ok(t) = chrono::DateTime::parse_from_rfc3339(s) { return Some(t.to_utc()); }
    if let Ok(t) = chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%S%.f") { return Some(t.and_utc()); }
    chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d").ok()?.and_hms_opt(0, 0, 0).map(|t| t.and_utc())
}

/// The fields of a table, as the compiler needs them.
pub trait Fields {
    /// The field's type as Postgres writes it, or nothing when there is no such field.
    fn type_of(&self, field: &str) -> Option<&str>;
}

/// A value sent beside a query, never inside it. Everything travels as text and the query says what it is.
#[derive(Clone, Debug, PartialEq)]
pub enum Param { Text(Option<String>), List(Vec<String>) }
impl ToSql for Param {
    fn to_sql(&self, ty: &Type, out: &mut BytesMut) -> Result<IsNull, Box<dyn std::error::Error + Sync + Send>> {
        match self { Self::Text(v) => v.to_sql(ty, out), Self::List(v) => v.to_sql(ty, out) }
    }
    fn accepts(ty: &Type) -> bool { matches!(*ty, Type::TEXT | Type::TEXT_ARRAY) }
    to_sql_checked!();
}
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Params(pub Vec<Param>);
impl Params {
    /// Adds a value and gives back its place: `$3::text`.
    pub fn text(&mut self, value: impl Into<String>) -> String { self.maybe(Some(value.into())) }
    pub fn maybe(&mut self, value: Option<String>) -> String { self.0.push(Param::Text(value)); format!("${}::text", self.0.len()) }
    pub fn list(&mut self, values: Vec<String>) -> String { self.0.push(Param::List(values)); format!("${}::text[]", self.0.len()) }
    pub fn refs(&self) -> Vec<&(dyn ToSql + Sync)> { self.0.iter().map(|p| p as &(dyn ToSql + Sync)).collect() }
}
/// A name as SQL writes it.
pub fn ident(name: &str) -> String { format!("\"{}\"", name.replace('"', "\"\"")) }

struct Field { sql: String, kind: Kind, ty: String }
impl Field {
    /// The field as text, for conditions about text. A time, a list or a yes/no is written differently in different places, so those are refused.
    fn text(&self) -> Result<String, PolicyError> {
        Ok(match self.kind {
            Kind::Text => self.sql.clone(),
            Kind::Json => format!("(CASE WHEN jsonb_typeof({0}) IN ('string', 'number') THEN {0} #>> '{{}}' END)", self.sql),
            Kind::Int | Kind::Number | Kind::Uuid | Kind::Other => format!("{}::text", self.sql),
            _ => return wrong(format!("{} is not text, and this condition is about text", self.sql)),
        })
    }
}
enum Side { Known(Value, ()), Field(Field) }
struct Compiler<'a> { ctx: &'a Value, policies: &'a Policies, table: &'a dyn Fields, alias: &'a str, params: &'a mut Params }

impl Compiler<'_> {
    fn side(&self, operand: &Operand) -> Result<Side, PolicyError> {
        if !operand.is_record() { return Ok(Side::Known(operand.known(self.ctx), ())); }
        let Operand::Path(path) = operand else { unreachable!() };
        let ty = self.table.type_of(&path[1]).ok_or_else(|| PolicyError(format!("there is no field called \"{}\"", path[1])))?;
        let sql = format!("{}.{}", self.alias, ident(&path[1]));
        if path.len() == 2 { return Ok(Side::Field(Field { sql, kind: Kind::of(ty), ty: ty.into() })); }
        if Kind::of(ty) != Kind::Json { return wrong(format!("\"{}\" has nothing inside it", path[1])); }
        // inside a JSON field; the path is part of the policy, never of a request
        let inner: Vec<String> = path[2..].iter().map(|p| format!("\"{}\"", p.replace('\\', "\\\\").replace('"', "\\\""))).collect();
        Ok(Side::Field(Field { sql: format!("({sql} #> '{{{}}}')", inner.join(",").replace('\'', "''")), kind: Kind::Json, ty: "jsonb".into() }))
    }
    fn cast(&mut self, field: &Field, text: String) -> String { let place = self.params.text(text); if field.kind == Kind::Text && field.ty == "text" { place } else { format!("({place})::{}", field.ty) } }

    /// Equality with one value. A number and its text are the same thing: ids are numbers in a table and text in a token.
    fn equals(&mut self, field: &Field, value: &Value) -> Option<String> {
        if field.kind == Kind::Json {
            let forms = json_forms(value);
            let places: Vec<String> = forms.into_iter().map(|f| format!("{} = ({})::jsonb", field.sql, self.params.text(f))).collect();
            return Some(if places.len() == 1 { places.into_iter().next().unwrap() } else { format!("({})", places.join(" OR ")) });
        }
        if let Kind::Other = field.kind { return value.as_str().map(|s| format!("{}::text = {}", field.sql, self.params.text(s))); }
        let text = field.kind.write(value, false)?;
        let cast = self.cast(field, text);
        Some(format!("{} = {cast}", field.sql))
    }
    fn is_null(field: &Field) -> String { if field.kind == Kind::Json { format!("({0} IS NULL OR {0} = 'null'::jsonb)", field.sql) } else { format!("{} IS NULL", field.sql) } }

    fn field_known(&mut self, op: Op, field: &Field, value: &Value, written_null: bool) -> Result<Where, PolicyError> {
        let some = |text: Option<String>| text.map_or(Where::None, Where::If);
        if matches!((op, &field.kind), (Op::Eq | Op::Ne, Kind::List(_))) && !value.is_null() { return wrong(format!("{} is a list; use \"contains\"", field.sql)); }
        Ok(match op {
            Op::Eq if value.is_null() => if written_null { Where::If(Self::is_null(field)) } else { Where::None },
            Op::Eq => some(self.equals(field, value)),
            Op::Ne if value.is_null() => Where::If(format!("NOT ({})", Self::is_null(field))),
            Op::Ne => match self.equals(field, value) { Some(text) => Where::If(format!("({text}) IS NOT TRUE")), None => Where::All },
            Op::Gt | Op::Gte | Op::Lt | Op::Lte => {
                if value.is_null() { return Ok(Where::None); }
                let sign = match op { Op::Gt => ">", Op::Gte => ">=", Op::Lt => "<", _ => "<=" };
                match field.kind {
                    Kind::Bool | Kind::Uuid | Kind::List(_) | Kind::Other => return wrong(format!("{} has no order", field.sql)),
                    Kind::Json => match value {
                        Value::Number(n) => { let place = self.params.text(n.to_string()); Where::If(format!("CASE WHEN jsonb_typeof({0}) = 'number' THEN ({0})::numeric {sign} ({place})::numeric ELSE false END", field.sql)) }
                        // a time in JSON is only text; what is not a time has no order with one
                        Value::String(text) => { let place = self.params.text(text.clone()); let dated = if moment(text).is_some() { format!(" AND ({} #>> '{{}}') ~ '^\\d{{4}}-\\d\\d-\\d\\d'", field.sql) } else { String::new() };
                            Where::If(format!("CASE WHEN jsonb_typeof({0}) = 'string'{dated} THEN ({0} #>> '{{}}') COLLATE \"C\" {sign} {place} ELSE false END", field.sql)) }
                        _ => Where::None,
                    },
                    _ => match field.kind.write(value, true) {
                        None if field.kind == Kind::Int && value.is_number() => { let place = self.params.text(value.to_string()); Where::If(format!("{} {sign} ({place})::numeric", field.sql)) }
                        None => Where::None,
                        Some(text) => { let cast = self.cast(field, text); let time = field.kind == Kind::Text && value.as_str().and_then(moment).is_some();
                            Where::If(match field.kind {
                                Kind::Text if time => format!("({0} ~ '^\\d{{4}}-\\d\\d-\\d\\d' AND {0} COLLATE \"C\" {sign} {cast})", field.sql),
                                Kind::Text => format!("{} COLLATE \"C\" {sign} {cast}", field.sql),
                                _ => format!("{} {sign} {cast}", field.sql),
                            }) }
                    },
                }
            }
            Op::In => {
                let Value::Array(list) = value else { return Ok(Where::None) };
                let mut parts = Vec::new();
                if matches!(field.kind, Kind::Json | Kind::Other) {
                    for v in list.iter().filter(|v| !v.is_null()) { if let Some(text) = self.equals(field, v) { parts.push(text); } }
                } else {
                    let texts: Vec<String> = list.iter().filter_map(|v| field.kind.write(v, false)).collect();
                    if !texts.is_empty() { let place = self.params.list(texts); parts.push(format!("{} = ANY(({place})::{}[])", field.sql, field.ty)); }
                }
                if written_null { parts.push(Self::is_null(field)); }
                match parts.len() { 0 => Where::None, 1 => Where::If(parts.remove(0)), _ => Where::If(format!("({})", parts.join(" OR "))) }
            }
            Op::Contains => match &field.kind {
                _ if value.is_null() => Where::None,
                Kind::List(inner) => match inner.write(value, false) {
                    None => Where::None,
                    Some(text) => { let place = self.params.text(text); Where::If(format!("({place})::{} = ANY({})", field.ty.trim_end_matches("[]"), field.sql)) }
                },
                Kind::Json => {
                    let mut text = String::from("(");
                    for (i, form) in json_forms(value).into_iter().enumerate() {
                        let place = self.params.text(format!("[{form}]"));
                        let _ = write!(text, "{}(jsonb_typeof({1}) = 'array' AND {1} @> ({place})::jsonb)", if i > 0 { " OR " } else { "" }, field.sql);
                    }
                    if let Some(part) = plain(value) { let place = self.params.text(part); let _ = write!(text, " OR strpos({}, {place}) > 0", field.text()?); }
                    text.push(')');
                    Where::If(text)
                }
                _ => match plain(value) { None => Where::None, Some(part) => { let place = self.params.text(part); Where::If(format!("strpos({}, {place}) > 0", field.text()?)) } },
            },
            Op::StartsWith | Op::EndsWith => match plain(value) {
                None => Where::None,
                Some(part) => {
                    let place = self.params.text(part);
                    let whole = field.text()?;
                    Where::If(if op == Op::StartsWith { format!("starts_with({whole}, {place})") } else { format!("right({whole}, length({place})) = {place}") })
                }
            },
            Op::Matches => match value.as_str() {
                None => Where::None,
                Some(pattern) => { let place = self.params.text(pattern); let whole = field.text()?; Where::If(format!("{whole} ~ {place}")) }
            },
            Op::Grants => return wrong("what is held must come from $auth"),
        })
    }

    fn known_field(&mut self, op: Op, value: &Value, field: &Field, written_null: bool) -> Result<Where, PolicyError> {
        match op {
            Op::Eq | Op::Ne => self.field_known(op, field, value, written_null),
            Op::Gt => self.field_known(Op::Lt, field, value, false),
            Op::Gte => self.field_known(Op::Lte, field, value, false),
            Op::Lt => self.field_known(Op::Gt, field, value, false),
            Op::Lte => self.field_known(Op::Gte, field, value, false),
            // "is what we know one of the field's values"
            Op::In => match field.kind { Kind::List(_) => self.field_known(Op::Contains, field, value, false), Kind::Json if !value.is_null() => {
                let mut parts = Vec::new();
                for form in json_forms(value) { let place = self.params.text(format!("[{form}]")); parts.push(format!("(jsonb_typeof({0}) = 'array' AND {0} @> ({place})::jsonb)", field.sql)); }
                Ok(Where::If(format!("({})", parts.join(" OR "))))
            } _ => Ok(Where::None) },
            // "is the field's value one of those we know"
            Op::Contains => match value {
                Value::Array(_) => self.field_known(Op::In, field, value, false),
                _ => match plain(value) { None => Ok(Where::None), Some(whole) => { let place = self.params.text(whole); Ok(Where::If(format!("strpos({place}, {}) > 0", field.text()?))) } },
            },
            Op::StartsWith | Op::EndsWith => match plain(value) {
                None => Ok(Where::None),
                Some(s) => { let place = self.params.text(s); let part = field.text()?;
                    Ok(Where::If(if op == Op::StartsWith { format!("starts_with({place}, {part})") } else { format!("right({place}, length({part})) = {part}") })) }
            },
            Op::Grants => {
                let Value::Array(held) = value else { return Ok(Where::None) };
                let patterns: Vec<String> = held.iter().filter_map(Value::as_str).map(like).collect();
                if patterns.is_empty() { return Ok(Where::None); }
                let place = self.params.list(patterns);
                Ok(Where::If(format!("{} LIKE ANY({place})", field.text()?)))
            }
            Op::Matches => wrong("the pattern must be written out"),
        }
    }

    fn field_field(&mut self, op: Op, a: &Field, b: &Field) -> Result<Where, PolicyError> {
        let numbers = |k: &Kind| matches!(k, Kind::Int | Kind::Number);
        let times = |k: &Kind| matches!(k, Kind::Time | Kind::Date);
        let alike = a.ty == b.ty || numbers(&a.kind) && numbers(&b.kind) || times(&a.kind) && times(&b.kind);
        let (left, right) = if alike || !matches!(op, Op::Eq | Op::Ne) { (a.sql.clone(), b.sql.clone()) } else { (a.text()?, b.text()?) };
        Ok(Where::If(match op {
            Op::Eq => format!("{left} = {right}"),
            Op::Ne => format!("{left} IS DISTINCT FROM {right}"),
            Op::Gt | Op::Gte | Op::Lt | Op::Lte => {
                if !(alike && (a.kind == Kind::Text || numbers(&a.kind) || times(&a.kind))) { return wrong("these two fields have no order between them"); }
                let sign = match op { Op::Gt => ">", Op::Gte => ">=", Op::Lt => "<", _ => "<=" };
                format!("{}{} {sign} {}", a.sql, if a.kind == Kind::Text { " COLLATE \"C\"" } else { "" }, b.sql)
            }
            Op::Contains => match &a.kind { Kind::List(_) => format!("{} = ANY({}::text[])", b.text()?, a.sql), _ => format!("strpos({}, {}) > 0", a.text()?, b.text()?) },
            _ => return wrong("cannot compare two fields this way"),
        }))
    }
}

/// How a value may stand in JSON: a whole number also as its text, and the other way round.
fn json_forms(value: &Value) -> Vec<String> {
    let mut forms = vec![value.to_string()];
    match value {
        Value::Number(n) if n.is_i64() => forms.push(json!(n.to_string()).to_string()),
        Value::String(s) if s.parse::<i64>().is_ok_and(|n| n.to_string() == *s) => forms.push(s.clone()),
        _ => {}
    }
    forms
}
fn plain(value: &Value) -> Option<String> { match value { Value::String(s) => Some(s.clone()), Value::Number(n) => Some(n.to_string()), _ => None }.filter(|s| !s.contains('\0')) }
/// A held permission (`posts:*`) as a LIKE pattern.
fn like(held: &str) -> String {
    let mut out = String::new();
    let wild = held.contains('*');
    for c in held.chars() { match c { '*' => out.push('%'), '?' if wild => out.push('_'), '%' | '_' | '\\' => { out.push('\\'); out.push(c); } c => out.push(c) } }
    out
}
/// Whether a held permission covers the one wanted.
pub fn grants(held: &str, wanted: &str) -> bool {
    if held == wanted || held == "*" { return true; }
    if !held.contains('*') { return false; }
    let mut pattern = String::from("(?s)^");
    for c in held.chars() { match c { '*' => pattern.push_str(".*"), '?' => pattern.push('.'), c => pattern.push_str(&regex::escape(&c.to_string())) } }
    pattern.push('$');
    Regex::new(&pattern).is_ok_and(|p| p.is_match(wanted))
}
fn truthy(value: &Value) -> bool {
    match value { Value::Null => false, Value::Bool(b) => *b, Value::Number(n) => n.as_f64() != Some(0.0), Value::String(s) => !s.is_empty(), Value::Array(a) => !a.is_empty(), Value::Object(o) => !o.is_empty() }
}
fn equal(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x == y || x.as_f64() == y.as_f64(),
        (Value::Number(n), Value::String(s)) | (Value::String(s), Value::Number(n)) => n.to_string() == *s,
        (Value::String(x), Value::String(y)) => x == y || matches!((moment(x), moment(y)), (Some(p), Some(q)) if p == q),
        _ => a == b,
    }
}
/// Only a full time: a date by itself could be any text.
fn moment(s: &str) -> Option<chrono::DateTime<chrono::Utc>> { if s.len() >= 19 && s.as_bytes().get(10) == Some(&b'T') { time(s) } else { None } }
fn compare(op: Op, a: &Value, b: &Value, written_null: bool) -> bool {
    let order = || match (a, b) {
        (Value::Number(x), Value::Number(y)) => match (x.as_i64(), y.as_i64()) { (Some(x), Some(y)) => Some(x.cmp(&y)), _ => x.as_f64()?.partial_cmp(&y.as_f64()?) },
        (Value::String(x), Value::String(y)) => Some(match (moment(x), moment(y)) { (Some(p), Some(q)) => p.cmp(&q), (Some(p), None) if time(y).is_some() => p.cmp(&time(y)?), (None, Some(q)) if time(x).is_some() => time(x)?.cmp(&q), (None, None) => x.cmp(y), _ => return None }),
        _ => None,
    };
    match op {
        Op::Eq => if a.is_null() && b.is_null() { written_null } else { equal(a, b) },
        Op::Ne => !equal(a, b),
        Op::Gt => order().is_some_and(|o| o.is_gt()), Op::Gte => order().is_some_and(|o| o.is_ge()),
        Op::Lt => order().is_some_and(|o| o.is_lt()), Op::Lte => order().is_some_and(|o| o.is_le()),
        Op::In => if a.is_null() { written_null } else { b.as_array().is_some_and(|list| list.iter().any(|v| equal(a, v))) },
        Op::Contains => match a {
            _ if b.is_null() => false,
            Value::Array(list) => list.iter().any(|v| equal(v, b)),
            Value::String(_) | Value::Number(_) => matches!((plain(a), plain(b)), (Some(a), Some(b)) if a.contains(&b)),
            _ => false,
        },
        Op::StartsWith => matches!((plain(a), plain(b)), (Some(a), Some(b)) if a.starts_with(&b)),
        Op::EndsWith => matches!((plain(a), plain(b)), (Some(a), Some(b)) if a.ends_with(&b)),
        Op::Matches => matches!((plain(a), b.as_str().and_then(|p| Regex::new(p).ok())), (Some(a), Some(p)) if p.is_match(&a)),
        Op::Grants => match (a.as_array(), plain(b)) { (Some(held), Some(wanted)) => held.iter().filter_map(Value::as_str).any(|h| grants(h, &wanted)), _ => false },
    }
}
