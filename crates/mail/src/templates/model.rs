//! Templates as they are sent to us, and what is checked before one is kept.

use kernel::{Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use super::render::{jinja, wrong};

/// The most one part of a template may take.
const LARGEST: usize = 512 << 10;

/// An empty list, for fields left out.
fn list_of() -> Value {
    json!([])
}

/// The status of a template when none is given.
fn published() -> String {
    "published".into()
}

/// An empty object, for fields left out.
fn nothing() -> Value {
    json!({})
}

/// Checks a template's name, which is part of its address and of the code that sends it.
pub fn name(name: &str) -> Result<()> {
    if name.len() <= 63
        && name.starts_with(|c: char| c.is_ascii_lowercase())
        && name
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-')
    {
        Ok(())
    } else {
        Err(Error::invalid(
            "A template's name is small letters, numbers, - and _, \
                and starts with a letter.",
        ))
    }
}

/// A whole template.
///
/// `subject`, `html` and `text` are what sending uses. What is being written in Studio waits in
/// `draft` until it is published.
#[derive(Deserialize)]
pub struct Body {
    pub name: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub subject: String,
    #[serde(default)]
    pub preheader: String,
    #[serde(default)]
    pub html: String,
    #[serde(default)]
    pub text: String,
    pub design: Option<Value>,
    pub draft: Option<Value>,
    #[serde(default = "published")]
    pub status: String,
    #[serde(default)]
    pub category: String,
    #[serde(default = "list_of")]
    pub tags: Value,
    #[serde(default)]
    pub folder: String,
    #[serde(default)]
    pub favorite: bool,
    #[serde(default = "list_of")]
    pub variables: Value,
}

impl Body {
    /// Checks the name and status, and that every part and every part of the draft can be read by
    /// the engine: a mistake is told while saving, not when an email should leave.
    pub fn check(&self) -> Result<()> {
        name(&self.name)?;
        if !["draft", "published", "archived"].contains(&self.status.as_str()) {
            return Err(Error::invalid(
                "A template is draft, published or archived.",
            ));
        }
        let env = jinja();
        for (what, own) in [
            ("subject", &self.subject),
            ("preheader", &self.preheader),
            ("html", &self.html),
            ("text", &self.text),
        ] {
            let draft = self
                .draft
                .as_ref()
                .and_then(|d| d[what].as_str())
                .unwrap_or_default();
            for (part, source) in [
                (what.to_owned(), own.as_str()),
                (format!("draft's {what}"), draft),
            ] {
                if source.len() > LARGEST {
                    return Err(Error::invalid(format!("The {part} is too large.")));
                }
                env.template_from_str(source)
                    .map_err(|e| wrong(&format!("The {part}"), &e))?;
            }
        }
        Ok(())
    }
}

/// What a new version is about, for the list of versions.
#[derive(Default, Deserialize)]
pub struct Publish {
    #[serde(default)]
    pub note: String,
}

/// The new name.
#[derive(Deserialize)]
pub struct Rename {
    pub to: String,
}

/// What a project's templates share: brand, palettes, saved blocks and folders. The server keeps it
/// for Studio and does not look inside.
#[derive(Deserialize)]
pub struct Kit {
    #[serde(default = "nothing")]
    pub brand: Value,
    #[serde(default = "list_of")]
    pub palettes: Value,
    #[serde(default = "list_of")]
    pub blocks: Value,
    #[serde(default = "list_of")]
    pub folders: Value,
}

/// Parts to try out with data, without saving anything.
#[derive(Deserialize)]
pub struct Preview {
    #[serde(default)]
    pub subject: String,
    #[serde(default)]
    pub html: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub data: Value,
}
