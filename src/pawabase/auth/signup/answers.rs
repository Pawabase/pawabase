//! What someone answered, checked against the questions.

use chrono::{Datelike, NaiveDate, Utc};
use serde_json::{Map, Value, json};

use super::{
    fields::{Place, place},
    form::{Form, Kind, Question, phone},
};
use crate::auth::{service::unprocessable, users};
use crate::engine::Result;

/// The answers, sorted to where they are kept.
#[derive(Default)]
pub struct Answers {
    pub name: Option<String>,
    pub username: Option<String>,
    pub phone: Option<String>,
    /// The rest of the profile.
    pub data: Map<String, Value>,
}

impl Form {
    /// Checks the answers of a sign-up. Everything that is wrong is said at once.
    ///
    /// What nobody asked for stays in the profile data as it was sent.
    pub fn collect(&self, given: Map<String, Value>) -> Result<Answers> {
        self.sort(given, false)
    }

    /// Checks a change to a profile: only what was sent, and nothing is needed. What only an admin
    /// may change is refused once it has a value.
    pub fn update(&self, given: Map<String, Value>, before: &Value) -> Result<Map<String, Value>> {
        let locked: Vec<Value> = given
            .iter()
            .filter(|(key, value)| self.locked.contains(key) && !same(&before[key.as_str()], value))
            .map(|(key, _)| problem(key, "can only be changed by an administrator"))
            .collect();
        if !locked.is_empty() {
            return Err(refused(locked));
        }
        self.sort(given, true).map(|a| a.data)
    }

    fn sort(&self, mut given: Map<String, Value>, partial: bool) -> Result<Answers> {
        let (mut answers, mut problems) = (Answers::default(), Vec::new());
        for question in self.questions(partial) {
            if partial
                && (!given.contains_key(&question.key) || place(&question.key) != Place::Data)
            {
                continue;
            }
            let sent = given.remove(&question.key).unwrap_or(Value::Null);
            match read(&question, &sent) {
                Err(message) => problems.push(problem(&question.key, &message)),
                Ok(None) if question.required && !partial => {
                    problems.push(problem(&question.key, "is needed"));
                }
                // empty takes a detail away again
                Ok(None) if partial => {
                    given.insert(question.key, Value::Null);
                }
                Ok(None) => {}
                Ok(Some(value)) => match place(&question.key) {
                    Place::Data => {
                        given.insert(question.key, value);
                    }
                    Place::Name => answers.name = value.as_str().map(str::to_owned),
                    Place::Username => match value.as_str().map(users::username).transpose() {
                        Ok(name) => answers.username = name,
                        Err(error) => problems.push(problem("username", &error.message)),
                    },
                    Place::Phone => answers.phone = value.as_str().map(str::to_owned),
                },
            }
        }
        if !problems.is_empty() {
            return Err(refused(problems));
        }
        if answers.name.is_none() && !partial {
            let parts = ["given_name", "family_name"].map(|k| given.get(k).and_then(Value::as_str));
            let joined = parts.into_iter().flatten().collect::<Vec<_>>().join(" ");
            answers.name = Some(joined).filter(|n| !n.is_empty());
        }
        answers.data = given;
        Ok(answers)
    }
}

/// Whether a value stays what it was, or is a first one.
fn same(before: &Value, after: &Value) -> bool {
    before.is_null() || before == "" || before == after
}

fn problem(field: &str, message: &str) -> Value {
    json!({"field": field, "message": message})
}

fn refused(problems: Vec<Value>) -> crate::engine::Error {
    let named: Vec<String> = problems
        .iter()
        .map(|p| {
            format!(
                "{} {}",
                p["field"].as_str().unwrap_or_default(),
                p["message"].as_str().unwrap_or_default()
            )
        })
        .collect();
    unprocessable(format!("{}.", named.join("; ").trim_end_matches('.')))
        .code("profile_incomplete")
        .details(Value::Array(problems))
}

/// One answer as it is kept, `None` for an empty one, or what is wrong with it.
fn read(question: &Question, sent: &Value) -> Result<Option<Value>, String> {
    if question.kind == Kind::Checkbox {
        let on = matches!(sent, Value::Bool(true)) || matches!(sent.as_str(), Some("true" | "on"));
        return Ok(on.then_some(Value::Bool(true)));
    }
    let text = match sent {
        Value::Null => return Ok(None),
        Value::String(text) => text.trim().to_owned(),
        Value::Number(number) => number.to_string(),
        _ => return Err("must be text".into()),
    };
    if text.is_empty() {
        return Ok(None);
    }
    let long = text.chars().count();
    if long > if question.kind == Kind::Textarea { 1000 } else { 200 } {
        return Err("is too long".into());
    }
    let within = |size: f64, unit: &str| match (question.min, question.max) {
        (Some(min), _) if size < min => Err(format!("must be at least {min}{unit}")),
        (_, Some(max)) if size > max => Err(format!("must be at most {max}{unit}")),
        _ => Ok(()),
    };
    match question.kind {
        Kind::Text | Kind::Textarea => within(long as f64, " characters")?,
        Kind::Number => {
            let number: f64 = text.parse().map_err(|_| "must be a number")?;
            if !number.is_finite() {
                return Err("must be a number".into());
            }
            within(number, "")?;
            let whole = number.fract() == 0.0 && number.abs() < 9e15;
            return Ok(Some(if whole { json!(number as i64) } else { json!(number) }));
        }
        Kind::Date => {
            let date = NaiveDate::parse_from_str(&text, "%Y-%m-%d")
                .map_err(|_| "must be a date, like 2000-12-31")?;
            if question.key == "birthdate" && (date > Utc::now().date_naive() || date.year() < 1900)
            {
                return Err("is not a date of birth".into());
            }
        }
        Kind::Tel => {
            return phone(&text).map(|p| Some(p.into())).ok_or("must be a phone number".into());
        }
        Kind::Url => {
            if !url::Url::parse(&text).is_ok_and(|u| matches!(u.scheme(), "https" | "http")) {
                return Err("must be a web address".into());
            }
        }
        Kind::Select if !question.options.contains(&text) => {
            return Err("must be one of the choices".into());
        }
        Kind::Select | Kind::Checkbox => {}
    }
    Ok(Some(text.into()))
}
