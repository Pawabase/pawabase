//! Filling in templates, in Jinja's language.
//!
//! Templates are written by people who may change the project, not by strangers, but one mistake
//! must not take the server down: the work and the size of the result are limited.

use kernel::{App, Error, Result};
use minijinja::{AutoEscape, Environment};
use serde_json::Value;

/// Steps one template may take: enough for a long list, not for a loop that never ends.
const FUEL: u64 = 400_000;

/// The engine. Python's string methods work too, because templates written for the earlier server
/// use them.
pub fn jinja() -> Environment<'static> {
    let mut env = Environment::new();
    env.set_fuel(Some(FUEL));
    // only HTML has something to escape; a subject says "&" as it is
    env.set_auto_escape_callback(|name| {
        if name == "html" {
            AutoEscape::Html
        } else {
            AutoEscape::None
        }
    });
    env.set_unknown_method_callback(minijinja_contrib::pycompat::unknown_method_callback);
    env
}

/// A template's mistake in the words of the engine, with the line it is on.
pub fn wrong(what: &str, error: &minijinja::Error) -> Error {
    Error::invalid(format!(
        "{what}: {}{}",
        error
            .detail()
            .map_or_else(|| error.kind().to_string(), str::to_owned),
        error
            .line()
            .map(|l| format!(" (line {l})"))
            .unwrap_or_default()
    ))
}

/// Fills in the three parts of an email with the same data.
pub fn fill(
    subject: &str,
    html: Option<&str>,
    text: Option<&str>,
    data: &Value,
) -> Result<(String, Option<String>, Option<String>)> {
    let env = jinja();
    let one = |name: &str, source: &str| {
        let made = env
            .render_named_str(name, source, data)
            .map_err(|e| wrong(&format!("The template's {name}"), &e))?;
        if made.len() > 4 << 20 {
            return Err(Error::invalid(format!(
                "The template's {name} is too large."
            )));
        }
        Ok(made)
    };
    Ok((
        one("subject", subject)?,
        html.map(|h| one("html", h)).transpose()?,
        text.map(|t| one("text", t)).transpose()?,
    ))
}

/// Fills in a published template by its name. One that was never published has no body, and is
/// refused.
pub async fn filled(
    app: &App,
    name: &str,
    data: &Value,
) -> Result<(String, Option<String>, Option<String>)> {
    let row = app
        .db()
        .await?
        .query_opt(
            "SELECT subject, html, \"text\", status FROM mail.templates WHERE name = $1",
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found(format!("There is no mail template called \"{name}\".")))?;
    let (html, text): (String, String) = (row.get(1), row.get(2));
    if html.is_empty() && text.is_empty() {
        return Err(Error::conflict(format!(
            "The mail template \"{name}\" is not published yet."
        )));
    }
    fill(
        row.get(0),
        Some(&html).filter(|h| !h.is_empty()).map(String::as_str),
        Some(&text).filter(|t| !t.is_empty()).map(String::as_str),
        data,
    )
}
