//! Keeps where we are and what was wrong there.

use crate::Field;
use ax1s_core::{Error, Result};
use serde_json::{Map, Value};
use std::{borrow::Cow, fmt::Write};

/// More than this is not collected: a list of a million wrong items must not become an answer with
/// a million messages.
const MOST: usize = 100;

/// One part of the way to a value: `phones`, `0` and `number` in `phones.0.number`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Step {
    /// A field, or a key of a map.
    Name(Cow<'static, str>),
    /// A place in a list, counted from 0.
    Index(usize),
}

impl From<&'static str> for Step {
    fn from(name: &'static str) -> Self {
        Step::Name(Cow::Borrowed(name))
    }
}

impl From<String> for Step {
    fn from(name: String) -> Self {
        Step::Name(Cow::Owned(name))
    }
}

impl From<usize> for Step {
    fn from(index: usize) -> Self {
        Step::Index(index)
    }
}

/// Collects what is wrong, and where. See [`Validate`](crate::Validate) for how to use it.
#[derive(Debug, Default)]
pub struct Checker {
    path: Vec<Step>,
    errors: Vec<(String, Cow<'static, str>)>,
}

impl Checker {
    /// A checker that has found nothing yet.
    pub fn new() -> Self {
        Self::default()
    }

    /// Starts checking the field with this name.
    pub fn field<'a, T: ?Sized>(&'a mut self, name: impl Into<Step>, value: &'a T) -> Field<'a, T> {
        Field::new(self, Some(name.into()), value)
    }

    /// Starts checking a value that has no name of its own, like the text in `struct Email(String)`.
    pub fn value<'a, T: ?Sized>(&'a mut self, value: &'a T) -> Field<'a, T> {
        Field::new(self, None, value)
    }

    /// Everything checked inside gets this name in front.
    pub fn at(&mut self, name: impl Into<Step>, check: impl FnOnce(&mut Checker)) {
        self.enter(name.into());
        check(self);
        self.leave();
    }

    /// Says that something is wrong here. Only the first 100 messages are kept.
    pub fn fail(&mut self, message: impl Into<Cow<'static, str>>) {
        if self.errors.len() >= MOST {
            return;
        }
        let error = (self.path(), message.into());
        if !self.errors.contains(&error) {
            self.errors.push(error);
        }
    }

    /// Whether nothing was wrong until now.
    pub fn is_ok(&self) -> bool {
        self.errors.is_empty()
    }

    /// Nothing, or one error with every message in its details.
    pub fn finish(self) -> Result {
        if self.errors.is_empty() {
            return Ok(());
        }
        let mut details = Map::new();
        for (path, message) in self.errors {
            let messages = details
                .entry(path)
                .or_insert_with(|| Value::Array(Vec::new()));
            if let Value::Array(messages) = messages {
                messages.push(Value::String(message.into_owned()));
            }
        }
        Err(Error::invalid("Some fields are not right.").details(details))
    }

    pub(crate) fn enter(&mut self, step: Step) {
        self.path.push(step);
    }

    pub(crate) fn leave(&mut self) {
        self.path.pop();
    }

    /// `phones.0.number`, or `value` when what is wrong is the whole.
    fn path(&self) -> String {
        let mut path = String::new();
        for step in &self.path {
            if !path.is_empty() {
                path.push('.');
            }
            match step {
                Step::Name(name) => path.push_str(name),
                Step::Index(index) => {
                    // Writing to a String cannot fail.
                    let _ = write!(path, "{index}");
                }
            }
        }
        if path.is_empty() {
            "value".into()
        } else {
            path
        }
    }
}
