//! Filling in a template: `{{name}}` is replaced with what it stands for, and nothing else happens.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

/// One email, before or after it is filled in.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Template {
    pub subject: String,
    pub text: String,
    pub html: String,
}

impl Template {
    /// Fills in all three parts. Values are escaped in the HTML, and line breaks are taken out of
    /// the subject.
    pub fn fill(&self, values: &HashMap<&str, String>) -> Self {
        Self {
            subject: fill(&self.subject, values, false).replace(['\r', '\n'], " "),
            text: fill(&self.text, values, false),
            html: fill(&self.html, values, true),
        }
    }
}

/// Fills in one part. A name without a value leaves nothing behind.
fn fill(text: &str, values: &HashMap<&str, String>, html: bool) -> String {
    let mut out = String::with_capacity(text.len());
    let mut parts = text.split("{{");
    out.push_str(parts.next().unwrap_or_default());
    for part in parts {
        match part.split_once("}}") {
            Some((name, rest)) => {
                if let Some(value) = values.get(name.trim()) {
                    if html {
                        out.push_str(&escape(value))
                    } else {
                        out.push_str(value)
                    }
                }
                out.push_str(rest);
            }
            None => {
                out.push_str("{{");
                out.push_str(part);
            }
        }
    }
    out
}

/// The names a text uses.
pub fn used(text: &str) -> impl Iterator<Item = &str> {
    text.split("{{")
        .skip(1)
        .filter_map(|rest| rest.split_once("}}").map(|(name, _)| name.trim()))
}

/// Text as it can stand in HTML, also inside quotes.
pub fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}
