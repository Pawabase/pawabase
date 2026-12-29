//! The details every project can ask for without describing them.

use super::form::{Kind, Question};

/// Where an answer is kept: most are profile data.
#[derive(Clone, Copy, PartialEq)]
pub enum Place {
    Name,
    Username,
    Phone,
    Data,
}

/// Key, what it is called, what kind of answer it takes, and the choices there are.
type Standard = (&'static str, &'static str, Kind, &'static [&'static str]);

const STANDARD: [Standard; 12] = [
    ("given_name", "First name", Kind::Text, &[]),
    ("family_name", "Last name", Kind::Text, &[]),
    ("name", "Full name", Kind::Text, &[]),
    ("username", "Username", Kind::Text, &[]),
    ("phone", "Phone number", Kind::Tel, &[]),
    ("birthdate", "Date of birth", Kind::Date, &[]),
    ("gender", "Gender", Kind::Select, &["Female", "Male", "Non-binary", "Prefer not to say"]),
    ("company", "Company", Kind::Text, &[]),
    ("job_title", "Job title", Kind::Text, &[]),
    ("website", "Website", Kind::Url, &[]),
    ("country", "Country", Kind::Text, &[]),
    ("address", "Address", Kind::Textarea, &[]),
];

/// Whether this is one of them.
pub fn known(key: &str) -> bool {
    STANDARD.iter().any(|(k, ..)| *k == key)
}

/// One of them as a question.
pub fn standard(key: &str, required: bool) -> Option<Question> {
    let (key, label, kind, options) = STANDARD.iter().find(|(k, ..)| *k == key)?;
    Some(Question {
        key: (*key).into(),
        label: (*label).into(),
        kind: *kind,
        required,
        options: options.iter().map(|o| (*o).into()).collect(),
        ..Default::default()
    })
}

/// Where the answer to a question is kept.
pub fn place(key: &str) -> Place {
    match key {
        "name" => Place::Name,
        "username" => Place::Username,
        "phone" => Place::Phone,
        _ => Place::Data,
    }
}
