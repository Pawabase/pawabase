//! A condition of SQL as one of ours.
//!
//! [`Convert::when`] answers "when is this true" or "when is this false". What cannot be said is
//! `false` in both: a rule that is not understood gives less, and never more. SQL's third answer,
//! unknown, is neither true nor false, so turning a condition around is not the same as `not`.

use serde_json::{Value, json};

use super::tree::Sql;

/// What names mean where a condition stands.
#[derive(Clone, Copy, Default)]
pub struct Place<'a> {
    /// The bucket a rule about files is read for; none for a table.
    pub bucket: Option<&'a str>,
}

/// One condition being changed, and what could not be.
#[derive(Default)]
pub struct Convert<'a> {
    pub place: Place<'a>,
    pub problems: Vec<String>,
    /// Columns that say who a row belongs to.
    pub owners: Vec<String>,
    pub roles: Vec<String>,
}

/// One side of a comparison.
enum Side {
    Value(Value),
    /// `$record.x`, with the column's name.
    Record(String, String),
    /// The bucket of the file.
    Bucket,
    User,
    Email,
    Now,
    /// The role of Postgres: `anon`, `authenticated`, `service_role`.
    Role,
    /// `role` as projects keep it in `app_metadata`.
    Claim,
    Level,
}

pub fn all(parts: Vec<Value>) -> Value {
    let mut found: Vec<Value> = Vec::new();
    for part in parts {
        let inner = part.get("all").and_then(Value::as_array).cloned();
        for one in inner.unwrap_or_else(|| vec![part]) {
            if one == json!(false) {
                return one;
            }
            if one != json!(true) && !found.contains(&one) {
                found.push(one);
            }
        }
    }
    match found.len() {
        0 => json!(true),
        1 => found.remove(0),
        _ => json!({"all": found}),
    }
}

pub fn any(parts: Vec<Value>) -> Value {
    let mut found: Vec<Value> = Vec::new();
    for part in parts {
        let inner = part.get("any").and_then(Value::as_array).cloned();
        for one in inner.unwrap_or_else(|| vec![part]) {
            if one == json!(true) {
                return one;
            }
            if one != json!(false) && !found.contains(&one) {
                found.push(one);
            }
        }
    }
    match found.len() {
        0 => json!(false),
        1 => found.remove(0),
        _ => json!({"any": found}),
    }
}

/// A text of theirs that starts with `$` is not a path of ours.
fn literal(value: &Value) -> Value {
    match value {
        Value::String(text) if text.starts_with('$') => json!(format!("${text}")),
        Value::Array(list) => list.iter().map(literal).collect(),
        other => other.clone(),
    }
}

fn signed_in(yes: bool) -> Value {
    json!({"authenticated": yes})
}

impl Convert<'_> {
    fn unknown(&mut self, why: &str) -> Value {
        if !self.problems.iter().any(|known| known == why) {
            self.problems.push(why.into());
        }
        json!(false)
    }

    /// When `sql` is true, or when it is false.
    pub fn when(&mut self, sql: &Sql, yes: bool) -> Value {
        match sql {
            Sql::Value(Value::Bool(value)) => json!(*value == yes),
            Sql::Value(Value::Null) => json!(false),
            Sql::Not(inner) => self.when(inner, !yes),
            Sql::And(a, b) | Sql::Or(a, b) => {
                let parts = vec![self.when(a, yes), self.when(b, yes)];
                if matches!(sql, Sql::And(..)) == yes { all(parts) } else { any(parts) }
            }
            Sql::Is(inner, what, turned) => self.is(inner, what, yes != *turned),
            Sql::Two(sign, a, b) => self.compare(sign, a, b, yes),
            Sql::Any(a, b) => self.one_of(a, b, yes),
            Sql::Column(_) => match self.side(sql) {
                Some(Side::Record(path, _)) => json!({"eq": [path, yes]}),
                _ => self.unknown("it uses a column that has no place here"),
            },
            Sql::Other(why) => self.unknown(why),
            Sql::Call(name, _) => self.unknown(&format!("it calls {name}()")),
            _ => self.unknown("it says something a policy cannot"),
        }
    }

    fn side(&self, sql: &Sql) -> Option<Side> {
        Some(match sql {
            Sql::Value(value) => Side::Value(value.clone()),
            Sql::List(list) => Side::Value(
                list.iter()
                    .map(|one| match one {
                        Sql::Value(value) => Some(value.clone()),
                        _ => None,
                    })
                    .collect::<Option<Vec<_>>>()?
                    .into(),
            ),
            Sql::Column(name) if name.contains('.') => return None,
            Sql::Column(name) => match (self.place.bucket, name.as_str()) {
                (None, _) => Side::Record(format!("$record.{name}"), name.clone()),
                (Some(_), "bucket_id") => Side::Bucket,
                (Some(_), "name") => Side::Record("$record.name".into(), name.clone()),
                (Some(_), "owner" | "owner_id") => {
                    Side::Record("$record.owner_id".into(), "owner_id".into())
                }
                _ => return None,
            },
            Sql::Call(name, given) if given.is_empty() => match name.as_str() {
                "auth.uid" => Side::User,
                "auth.email" => Side::Email,
                "auth.role" => Side::Role,
                "now" => Side::Now,
                _ => return None,
            },
            // the first folder of a file's name
            Sql::At(list, place) => match (&**list, &**place) {
                (Sql::Call(name, given), Sql::Value(first))
                    if self.place.bucket.is_some()
                        && name == "storage.foldername"
                        && *given == [Sql::Column("name".into())]
                        && *first == json!(1) =>
                {
                    Side::Record("$record.folder".into(), "folder".into())
                }
                _ => return None,
            },
            Sql::Two(sign, ..) if sign.starts_with("->") => match claim(sql)?.join(".").as_str() {
                "sub" => Side::User,
                "email" => Side::Email,
                "role" => Side::Role,
                "aal" => Side::Level,
                "app_metadata.role" | "user_role" => Side::Claim,
                _ => return None,
            },
            _ => return None,
        })
    }

    fn compare(&mut self, sign: &str, a: &Sql, b: &Sql, yes: bool) -> Value {
        let (Some(left), Some(right)) = (self.side(a), self.side(b)) else {
            return self.unknown("it compares something a policy cannot read");
        };
        if sign.ends_with("~~") {
            return self.like(left, right, yes != sign.starts_with('!'));
        }
        // the caller goes to the left
        let theirs = |side: &Side| !matches!(side, Side::Value(_) | Side::Record(..) | Side::Now);
        let (left, right, sign) = if theirs(&right) && !theirs(&left) {
            let turned = match sign {
                "<" => ">",
                ">" => "<",
                "<=" => ">=",
                ">=" => "<=",
                same => same,
            };
            (right, left, turned)
        } else {
            (left, right, sign)
        };
        let same = match sign {
            "=" => Some(yes),
            "<>" | "!=" => Some(!yes),
            _ => None,
        };
        match (left, right, same) {
            // nothing equals null, nor differs from it
            (Side::Value(Value::Null), ..) | (_, Side::Value(Value::Null), _) => json!(false),
            (Side::Bucket, Side::Value(name), Some(same)) => {
                json!((name.as_str() == self.place.bucket) == same)
            }
            (Side::Role, Side::Value(role), Some(same)) => match role.as_str() {
                Some("authenticated") => signed_in(same),
                Some("anon") => signed_in(!same),
                // a secret key goes past policies
                Some("service_role") => json!(!same),
                _ => self.unknown("it names a role of Postgres that is not here"),
            },
            (Side::Claim, Side::Value(Value::String(role)), Some(true)) => {
                self.role(&role);
                json!({"role": role})
            }
            (Side::Level, Side::Value(Value::String(level)), Some(true)) => {
                json!({"aal": level})
            }
            (Side::User, Side::Record(_, column), Some(true)) => {
                if !self.owners.contains(&column) {
                    self.owners.push(column.clone());
                }
                json!({"owner": column})
            }
            (Side::User | Side::Email, Side::User | Side::Email | Side::Now, _) => {
                self.unknown("it compares the caller with themselves")
            }
            (left @ (Side::User | Side::Email), right, Some(same)) => {
                let who = if matches!(left, Side::User) { "$auth.user_id" } else { "$auth.email" };
                let Some(other) = path(&right) else {
                    return self.unknown("it compares the caller with something unknown");
                };
                all(vec![signed_in(true), json!({if same { "eq" } else { "ne" }: [other, who]})])
            }
            (left, right, _) => {
                let (Some(a), Some(b)) = (path(&left), path(&right)) else {
                    return self.unknown("it compares something a policy cannot read");
                };
                let word = match (sign, yes) {
                    ("=", true) | ("<>" | "!=", false) => "eq",
                    ("=", false) | ("<>" | "!=", true) => "ne",
                    ("<", true) | (">=", false) => "lt",
                    ("<=", true) | (">", false) => "lte",
                    (">", true) | ("<=", false) => "gt",
                    (">=", true) | ("<", false) => "gte",
                    _ => return self.unknown("it compares in a way a policy cannot"),
                };
                json!({word: [a, b]})
            }
        }
    }

    fn role(&mut self, role: &str) {
        if !self.roles.iter().any(|known| known == role) {
            self.roles.push(role.into());
        }
    }

    fn one_of(&mut self, a: &Sql, b: &Sql, yes: bool) -> Value {
        let (Some(left), Some(right)) = (self.side(a), self.side(b)) else {
            return self.unknown("it compares something a policy cannot read");
        };
        match (left, right) {
            // a null in the list makes "not one of them" unknown
            (_, Side::Value(Value::Array(list))) if list.contains(&Value::Null) => {
                self.unknown("it has a list with nothing in it")
            }
            (Side::Bucket, Side::Value(Value::Array(list))) => {
                json!(list.iter().any(|one| one.as_str() == self.place.bucket) == yes)
            }
            (Side::Claim, Side::Value(Value::Array(list))) if yes => {
                for role in list.iter().filter_map(Value::as_str) {
                    self.role(role);
                }
                if list.is_empty() { json!(false) } else { json!({"role": list}) }
            }
            (Side::Record(path, _), Side::Value(list @ Value::Array(_))) => {
                let test = json!({"in": [path, literal(&list)]});
                if yes { test } else { json!({"all": [{"exists": path}, {"not": test}]}) }
            }
            (Side::User, Side::Record(path, _)) if yes => {
                all(vec![signed_in(true), json!({"contains": [path, "$auth.user_id"]})])
            }
            (Side::Value(value), Side::Record(path, _)) if yes && !value.is_null() => {
                json!({"contains": [path, literal(&value)]})
            }
            _ => self.unknown("it looks in a list in a way a policy cannot"),
        }
    }

    fn is(&mut self, inner: &Sql, what: &Value, yes: bool) -> Value {
        match (self.side(inner), what) {
            (Some(Side::User), Value::Null) => signed_in(!yes),
            (Some(Side::Record(path, _)), Value::Null) if yes => {
                json!({"not": {"exists": path}})
            }
            (Some(Side::Record(path, _)), Value::Null) => json!({"exists": path}),
            (Some(Side::Record(path, _)), what) if yes => json!({"eq": [path, what]}),
            // `IS NOT TRUE` is also so for nothing at all
            (Some(Side::Record(path, _)), Value::Bool(what)) => {
                json!({"any": [{"not": {"exists": path}}, {"eq": [path, !what]}]})
            }
            (None, Value::Bool(what)) if yes => self.when(inner, *what),
            _ => self.unknown("it asks whether something is there that a policy cannot read"),
        }
    }

    fn like(&mut self, left: Side, right: Side, yes: bool) -> Value {
        let (Side::Record(path, _), Side::Value(Value::String(pattern))) = (left, right) else {
            return self.unknown("it uses LIKE with something that is not a text");
        };
        let (open, close) = (pattern.starts_with('%'), pattern.ends_with('%'));
        let body = pattern.trim_matches('%');
        if body.is_empty() || body.contains(['%', '_', '\\']) {
            return self.unknown("it uses a pattern a policy cannot say");
        }
        let word = match (open, close) {
            (true, true) => "contains",
            (false, true) => "starts_with",
            (true, false) => "ends_with",
            (false, false) => "eq",
        };
        let test = json!({word: [path, literal(&json!(body))]});
        if yes { test } else { json!({"all": [{"exists": path}, {"not": test}]}) }
    }
}

/// A side as a policy writes it.
fn path(side: &Side) -> Option<Value> {
    Some(match side {
        Side::Value(value) if !value.is_null() => literal(value),
        Side::Record(path, _) => json!(path),
        Side::User => json!("$auth.user_id"),
        Side::Email => json!("$auth.email"),
        Side::Now => json!("$now"),
        _ => return None,
    })
}

/// `["app_metadata", "role"]` for `auth.jwt() -> 'app_metadata' ->> 'role'`.
fn claim(sql: &Sql) -> Option<Vec<String>> {
    match sql {
        Sql::Call(name, given) if name == "auth.jwt" && given.is_empty() => Some(vec![]),
        Sql::Two(sign, inner, key) if sign.starts_with("->") => {
            let mut path = claim(inner)?;
            let Sql::Value(Value::String(key)) = &**key else { return None };
            path.push(key.clone());
            Some(path)
        }
        _ => None,
    }
}
