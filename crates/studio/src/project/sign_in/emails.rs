//! The mails of signing in, in somebody's own words.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::people::MAILS;
use crate::request::text;

/// A text with places for values as the server writes them, with two braces.
fn double(text: &str) -> String {
    text.replace('{', "{{").replace('}', "}}")
}
/// Changes the mails that are different now, and gives those that are left out the server's own words again.
pub async fn change_emails(studio: &Studio, before: &Value, after: &Value) -> Result<()> {
    let Some(emails) = after["emails"].as_object() else {
        return Ok(());
    };
    let was = before["emails"].as_object().cloned().unwrap_or_default();
    for (kind, own) in emails
        .iter()
        .filter(|(kind, own)| was.get(*kind) != Some(*own))
    {
        save_email(studio, kind, own).await?;
    }
    for kind in was.keys().filter(|kind| !emails.contains_key(*kind)) {
        if let Some((_, ours, _)) = MAILS.iter().find(|(known, ..)| known == kind) {
            studio
                .ask("DELETE", &format!("/auth/v1/manage/templates/{ours}"), None)
                .await?;
        }
    }
    Ok(())
}

/// The pages write plain words; the email gets the look the others have.
///
/// Paragraphs are parted by an empty line. The one with the link becomes a button with the rest of its words on it, and a code by itself is set large. What was
/// written is escaped, so it is text in the mail whatever it says.
async fn save_email(studio: &Studio, kind: &str, own: &Value) -> Result<()> {
    let (_, ours, _) = MAILS
        .iter()
        .find(|(k, ..)| *k == kind)
        .ok_or_else(|| Error::invalid(format!("There is no email called \"{kind}\".")))?;
    let at = format!("/auth/v1/manage/templates/{ours}");
    let usual = studio.get(&at).await?["default"].clone();
    let or = |name: &str| {
        own[name]
            .as_str()
            .filter(|w| !w.trim().is_empty())
            .map_or_else(|| text(&usual, name).to_owned(), double)
    };
    let (subject, words) = (or("subject"), or("text"));
    let safe = |plain: &str| {
        plain
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;")
    };
    let html: String = words.split("\n\n").map(str::trim).filter(|paragraph| !paragraph.is_empty()).map(|paragraph| match paragraph {
        paragraph if paragraph.contains("{{link}}") => { let label = paragraph.replace("{{link}}", "").trim().trim_end_matches(':').trim().to_owned(); format!("<p style=\"margin:0 0 20px\"><a href=\"{{{{link}}}}\" \
             style=\"display:inline-block;padding:10px \
             18px;border-radius:8px;background:#18181b;color:#fff;text-decoration:none\">{}</a></p>", if label.is_empty() || label.len() > 60 { "Continue".into() } else { safe(&label) }) }
        "{{code}}" => "<p style=\"margin:0 0 \
             20px;font-size:28px;font-weight:600;letter-spacing:4px\">{{code}}</p>".into(),
        paragraph => format!("<p style=\"margin:0 0 20px\">{}</p>", safe(paragraph).replace('\n', "<br>")),
    }).collect();
    let html = format!(
        "<!doctype html><html><body style=\"margin:0;padding:32px \
             16px;background:#fff;color:#18181b;font:15px/1.5 system-ui,sans-serif\"><div \
             style=\"max-width:460px;margin:0 auto\">{html}</div></body></html>"
    );
    studio
        .ask(
            "PUT",
            &at,
            Some(json!({"subject": subject, "text": words, "html": html})),
        )
        .await?;
    Ok(())
}
