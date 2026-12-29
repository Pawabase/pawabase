//! SQL conditions as a tree.
//!
//! Only what a policy can say is read. Everything else is kept as [`Sql::Other`], or the whole is
//! given up: what is not understood must never pass for something that was.

use serde_json::{Value, json};

use super::words::{Word, words};

/// A piece of a condition. Casts are left out: values are compared by what they say.
#[derive(Clone, Debug, PartialEq)]
pub enum Sql {
    Value(Value),
    /// A column. What stands before it is the table of the policy itself.
    Column(String),
    /// A function by its whole name, and what it is given.
    Call(String, Vec<Sql>),
    /// `left sign right`
    Two(String, Box<Sql>, Box<Sql>),
    /// `left = ANY (right)`
    Any(Box<Sql>, Box<Sql>),
    And(Box<Sql>, Box<Sql>),
    Or(Box<Sql>, Box<Sql>),
    Not(Box<Sql>),
    /// `IS NULL`, `IS TRUE`, `IS FALSE`; and whether it says `NOT`.
    Is(Box<Sql>, Value, bool),
    List(Vec<Sql>),
    /// `list[n]`
    At(Box<Sql>, Box<Sql>),
    /// Something no policy can say, such as a question to another table.
    Other(&'static str),
}

/// A value as another type. One that is written down is itself; one that is read may only change
/// how it is written, since a moment as a date is something else.
fn cast(inner: Sql, kind: &str) -> Sql {
    let number = matches!(kind, "integer" | "bigint" | "smallint" | "numeric" | "real" | "double");
    match inner {
        Sql::Value(Value::String(text)) if number => {
            Sql::Value(serde_json::from_str(&text).unwrap_or(json!(text)))
        }
        known @ (Sql::Value(_) | Sql::List(_) | Sql::Other(_)) => known,
        known if matches!(kind, "text" | "uuid" | "character" | "json" | "jsonb") => known,
        known if number || matches!(kind, "text[]" | "uuid[]") => known,
        _ => Sql::Other("it changes the type of a field"),
    }
}

struct Reader {
    words: Vec<Word>,
    at: usize,
    depth: usize,
}

/// Reads one. `None` when it is not all understood.
pub fn read(text: &str) -> Option<Sql> {
    let mut reader = Reader { words: words(text)?, at: 0, depth: 0 };
    let sql = reader.either()?;
    (reader.at == reader.words.len()).then_some(sql)
}

const SUBSELECT: &str = "it asks another table";

impl Reader {
    fn peek(&self) -> Option<&Word> {
        self.words.get(self.at)
    }

    fn take_sign(&mut self, sign: &str) -> bool {
        let there = self.peek().is_some_and(|word| word.is(sign));
        self.at += there as usize;
        there
    }

    fn take(&mut self, keyword: &str) -> bool {
        let there = self.peek().is_some_and(|word| word.says(keyword));
        self.at += there as usize;
        there
    }

    fn either(&mut self) -> Option<Sql> {
        self.depth += 1;
        if self.depth > 60 {
            return None;
        }
        let mut left = self.both()?;
        while self.take("or") {
            left = Sql::Or(left.into(), self.both()?.into());
        }
        self.depth -= 1;
        Some(left)
    }

    fn both(&mut self) -> Option<Sql> {
        let mut left = self.not()?;
        while self.take("and") {
            left = Sql::And(left.into(), self.not()?.into());
        }
        Some(left)
    }

    fn not(&mut self) -> Option<Sql> {
        let mut turned = false;
        while self.take("not") {
            turned = !turned;
        }
        let inner = self.is()?;
        Some(if turned { Sql::Not(inner.into()) } else { inner })
    }

    fn is(&mut self) -> Option<Sql> {
        let left = self.compared()?;
        if !self.take("is") {
            return Some(left);
        }
        let turned = self.take("not");
        let what = match () {
            () if self.take("null") => Value::Null,
            () if self.take("true") => json!(true),
            () if self.take("false") => json!(false),
            () => return None,
        };
        Some(Sql::Is(left.into(), what, turned))
    }

    fn compared(&mut self) -> Option<Sql> {
        let left = self.reached()?;
        if self.take("in") {
            if !self.take_sign("(") {
                return None;
            }
            self.skip()?;
            return Some(Sql::Other(SUBSELECT));
        }
        let Some(Word::Sign(sign)) = self.peek().cloned() else { return Some(left) };
        if !matches!(sign.as_str(), "=" | "<>" | "!=" | "<" | "<=" | ">" | ">=" | "~~" | "!~~") {
            return Some(left);
        }
        self.at += 1;
        if self.take("any") {
            if sign != "=" || !self.take_sign("(") {
                return None;
            }
            let right = self.inside()?;
            return Some(Sql::Any(left.into(), right.into()));
        }
        if self.peek()?.says("all") {
            return None;
        }
        Some(Sql::Two(sign, left.into(), self.reached()?.into()))
    }

    /// `->`, `->>` and arithmetic, all from the left. Postgres prints brackets where it matters.
    fn reached(&mut self) -> Option<Sql> {
        let mut left = self.cast()?;
        while let Some(Word::Sign(sign)) = self.peek().cloned() {
            if !matches!(sign.as_str(), "->" | "->>" | "+" | "-" | "*" | "/" | "||" | "%") {
                break;
            }
            self.at += 1;
            left = Sql::Two(sign, left.into(), self.cast()?.into());
        }
        Some(left)
    }

    fn cast(&mut self) -> Option<Sql> {
        let mut inner = self.single()?;
        loop {
            if self.take_sign("::") {
                let kind = self.kind()?;
                inner = cast(inner, &kind);
            } else if self.take_sign("[") {
                let place = self.either()?;
                if !self.take_sign("]") {
                    return None;
                }
                inner = Sql::At(inner.into(), place.into());
            } else {
                return Some(inner);
            }
        }
    }

    /// The name of a type, without its schema. One with a length cuts values off, and is not read.
    fn kind(&mut self) -> Option<String> {
        let mut last;
        loop {
            let Word::Name(name, quoted) = self.words.get(self.at)?.clone() else { return None };
            self.at += 1;
            let name = if quoted { String::new() } else { name.to_lowercase() };
            match name.as_str() {
                "character" => drop(self.take("varying")),
                "double" => drop(self.take("precision")),
                "timestamp" | "time" if self.take("with") || self.take("without") => {
                    if !(self.take("time") && self.take("zone")) {
                        return None;
                    }
                }
                _ => {}
            }
            last = name;
            if !self.take_sign(".") {
                break;
            }
        }
        if self.peek().is_some_and(|word| word.is("(")) {
            return None;
        }
        if self.take_sign("[") {
            self.take_sign("]").then_some(())?;
            last.push_str("[]");
        }
        Some(last)
    }

    fn single(&mut self) -> Option<Sql> {
        let word = self.words.get(self.at)?.clone();
        self.at += 1;
        match word {
            Word::Text(text) => Some(Sql::Value(json!(text))),
            Word::Number(number) => Some(Sql::Value(serde_json::from_str(&number).ok()?)),
            Word::Sign(sign) if sign == "-" => match self.single()? {
                Sql::Value(Value::Number(n)) => {
                    Some(Sql::Value(serde_json::from_str(&format!("-{n}")).ok()?))
                }
                _ => None,
            },
            Word::Sign(sign) if sign == "(" => self.inside(),
            Word::Sign(_) => None,
            Word::Name(name, quoted) => self.named(name, quoted),
        }
    }

    /// What is in brackets, whose first was read: a condition, or `SELECT` of one without a table.
    fn inside(&mut self) -> Option<Sql> {
        let from = self.at;
        if self.take("select") {
            let found = self.either();
            if found.is_some() && self.take("as") {
                self.at += 1;
            }
            if found.is_some() && self.take_sign(")") {
                return found;
            }
            self.at = from;
            self.skip()?;
            return Some(Sql::Other(SUBSELECT));
        }
        let found = self.either()?;
        self.take_sign(")").then_some(found)
    }

    /// Goes past the bracket that closes the one that was read.
    fn skip(&mut self) -> Option<()> {
        let mut open = 1;
        while open > 0 {
            let word = self.words.get(self.at)?;
            open += word.is("(") as i32 - word.is(")") as i32;
            self.at += 1;
        }
        Some(())
    }

    fn named(&mut self, name: String, quoted: bool) -> Option<Sql> {
        let keyword = if quoted { String::new() } else { name.to_lowercase() };
        match keyword.as_str() {
            "true" => return Some(Sql::Value(json!(true))),
            "false" => return Some(Sql::Value(json!(false))),
            "null" => return Some(Sql::Value(Value::Null)),
            "current_timestamp" => return Some(Sql::Call("now".into(), vec![])),
            "exists" => {
                self.take_sign("(").then_some(())?;
                self.skip()?;
                return Some(Sql::Other(SUBSELECT));
            }
            "array" if self.take_sign("[") => {
                return self.listed("]").map(Sql::List);
            }
            // these begin something with a grammar of its own
            "case" | "row" | "array" | "select" | "interval" | "current_user" | "session_user" => {
                return None;
            }
            _ => {}
        }
        let mut path = vec![name];
        while self.take_sign(".") {
            let Word::Name(next, _) = self.words.get(self.at)?.clone() else { return None };
            path.push(next);
            self.at += 1;
        }
        if self.take_sign("(") {
            return Some(Sql::Call(path.join(".").to_lowercase(), self.listed(")")?));
        }
        path.pop().map(Sql::Column)
    }

    fn listed(&mut self, end: &str) -> Option<Vec<Sql>> {
        let mut all = Vec::new();
        if self.take_sign(end) {
            return Some(all);
        }
        loop {
            all.push(self.either()?);
            if self.take_sign(end) {
                return Some(all);
            }
            self.take_sign(",").then_some(())?;
        }
    }
}
