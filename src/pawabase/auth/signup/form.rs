//! The questions an admin chose.

use std::collections::{BTreeMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use super::fields::{known, standard};

/// The most questions of a project's own.
const MOST_CUSTOM: usize = 12;

/// Whether a standard detail is asked for.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Off,
    Optional,
    Required,
}

/// What kind of answer a question takes.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    #[default]
    Text,
    Textarea,
    Number,
    Date,
    Tel,
    Url,
    Select,
    Checkbox,
}

/// One question. For text, `min` and `max` count characters.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Question {
    pub key: String,
    pub label: String,
    #[serde(rename = "type")]
    pub kind: Kind,
    pub required: bool,
    /// Not chosen counts as yes. `false`: part of the profile, but not asked at sign-up.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ask: Option<bool>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub placeholder: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub help: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub options: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub min: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max: Option<f64>,
}

/// Everything about signing up that an admin can choose to ask.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Form {
    /// What people may type to sign in: `email` always, and `username` and `phone`.
    pub sign_in_with: Vec<String>,
    pub attributes: BTreeMap<String, Mode>,
    pub custom: Vec<Question>,
    /// What only an admin changes once it has a value.
    pub locked: Vec<String>,
    /// What is copied into access tokens, where only listed details are.
    pub claims: Vec<String>,
    /// How a sign-up page lays it out: `auto`, `single` or `two`.
    pub steps: String,
}

impl Default for Form {
    fn default() -> Self {
        Self {
            sign_in_with: vec!["email".into()],
            attributes: BTreeMap::new(),
            custom: vec![],
            locked: vec![],
            claims: vec![],
            steps: "auto".into(),
        }
    }
}

/// A key: small letters, digits and underscores, starting with a letter.
fn is_key(key: &str) -> bool {
    key.len() <= 32
        && key.starts_with(|c: char| c.is_ascii_lowercase())
        && key.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

impl Form {
    /// Whether people may type this kind of thing to sign in.
    pub fn signs_in_with(&self, what: &str) -> bool {
        self.sign_in_with.iter().any(|w| w == what)
    }

    /// What is wrong with the form, if anything.
    pub fn problem(&self) -> Option<String> {
        if !self.signs_in_with("email")
            || self.sign_in_with.iter().any(|w| !matches!(&**w, "email" | "username" | "phone"))
        {
            return Some("sign_in_with has email, and may have username and phone".into());
        }
        if let Some(key) = self.attributes.keys().find(|key| !known(key)) {
            return Some(format!("there is no standard detail called {key}"));
        }
        if !matches!(&*self.steps, "auto" | "single" | "two") {
            return Some("steps is auto, single or two".into());
        }
        if self.custom.len() > MOST_CUSTOM || self.locked.len() > 100 || self.claims.len() > 100 {
            return Some("a list is too long".into());
        }
        let mut seen = HashSet::new();
        self.custom.iter().find_map(|question| {
            let key = &question.key;
            let wrong = |what: &str| Some(format!("question \"{key}\": {what}"));
            if !is_key(key) || known(key) || matches!(&**key, "email" | "password") {
                return wrong(
                    "its key is small letters, digits and underscores, and not a name we use",
                );
            }
            if !seen.insert(key) {
                return wrong("there are two with this key");
            }
            if question.label.trim().is_empty() || question.label.chars().count() > 80 {
                return wrong("its label has 1 to 80 characters");
            }
            if question.help.len() > 300 || question.placeholder.len() > 300 {
                return wrong("its help is too long");
            }
            if question.kind == Kind::Select && question.options.is_empty()
                || question.options.len() > 50
                || question.options.iter().any(|o| o.is_empty() || o.len() > 200)
            {
                return wrong("it needs 1 to 50 choices");
            }
            None
        })
    }

    /// Every question, the standard ones first. `all`: also those that are not asked at sign-up.
    pub fn questions(&self, all: bool) -> Vec<Question> {
        let mut found: Vec<Question> = Vec::new();
        for (key, mode) in &self.attributes {
            let must = self.signs_in_with(key);
            if *mode != Mode::Off || must {
                found.extend(standard(key, *mode == Mode::Required || must));
            }
        }
        for key in ["username", "phone"] {
            if self.signs_in_with(key) && !self.attributes.contains_key(key) {
                found.extend(standard(key, true));
            }
        }
        found.extend(self.custom.iter().filter(|q| all || q.ask != Some(false)).cloned());
        found
    }

    /// As a sign-up page needs it.
    pub fn view(&self) -> Value {
        json!({
            "sign_in_with": self.sign_in_with,
            "fields": self.questions(false),
            "steps": self.steps,
        })
    }
}

/// A phone number as it is kept and compared: its digits, and the plus when there is one.
pub fn phone(given: &str) -> Option<String> {
    let given = given.trim();
    let (plus, rest) = match given.strip_prefix('+') {
        Some(rest) => ("+", rest),
        None => ("", given),
    };
    if !rest.chars().all(|c| c.is_ascii_digit() || " ()-.".contains(c)) {
        return None;
    }
    let digits: String = rest.chars().filter(char::is_ascii_digit).collect();
    (6..=15).contains(&digits.len()).then(|| format!("{plus}{digits}"))
}
