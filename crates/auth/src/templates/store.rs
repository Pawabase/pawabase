//! An admin's own emails, in `auth.templates`.

use deadpool_postgres::GenericClient;
use kernel::Result;
use serde_json::{Value, json};

use super::{
    fill::{Template, used},
    ours::ours,
};
use crate::service::unprocessable;

/// The email to send, and whether an admin changed it.
pub async fn load(client: &impl GenericClient, name: &str) -> Result<(Template, bool)> {
    let ours = ours(name)?;
    Ok(
        match client
            .query_opt(
                "SELECT subject, text, html FROM auth.templates WHERE name = $1",
                &[&name],
            )
            .await?
        {
            Some(row) => (
                Template {
                    subject: row.get(0),
                    text: row.get(1),
                    html: row.get(2),
                },
                true,
            ),
            None => (ours.template(), false),
        },
    )
}

/// One email as Studio shows it, next to what it may use and what we wrote.
pub async fn view(client: &impl GenericClient, name: &str) -> Result<Value> {
    let (template, changed) = load(client, name).await?;
    Ok(json!({
        "name": name,
        "subject": template.subject,
        "text": template.text,
        "html": template.html,
        "changed": changed,
        "variables": ours(name)?.variables,
        "default": ours(name)?.template(),
    }))
}

/// Keeps an admin's own version.
///
/// Refused when it uses a name that means nothing there, or when the text leaves out the link or
/// code the email exists for.
pub async fn save(client: &impl GenericClient, name: &str, template: &Template) -> Result<()> {
    let ours = ours(name)?;
    if template.subject.trim().is_empty()
        || template.subject.len() > 300
        || template.subject.contains(['\r', '\n'])
    {
        return Err(unprocessable(
            "The subject is one line of at most 300 characters.",
        ));
    }
    if template.text.trim().is_empty()
        || template.text.len() > 50_000
        || template.html.len() > 200_000
    {
        return Err(unprocessable(
            "An email needs its text, of at most 50 KB, and may have HTML of at most 200 \
                KB.",
        ));
    }
    for part in [&template.subject, &template.text, &template.html] {
        for name in used(part) {
            if !ours.variables.contains(&name) {
                return Err(unprocessable(format!(
                    "{{{{{name}}}}} means nothing in this email; it knows {}.",
                    ours.variables.join(", ")
                )));
            }
        }
    }
    for needed in ["link", "code"] {
        if ours.variables.contains(&needed)
            && !used(&template.text).any(|n| n == needed || needed == "link" && n == "token")
        {
            return Err(unprocessable(format!(
                "The text needs {{{{{needed}}}}}: without it the email leads nowhere."
            )));
        }
    }
    client
        .execute(
            "INSERT INTO auth.templates (name, subject, text, html) \
                VALUES ($1, $2, $3, $4) ON CONFLICT (name) \
                DO UPDATE SET subject = excluded.subject, text = excluded.text, \
                html = excluded.html, updated_at = now()",
            &[&name, &template.subject, &template.text, &template.html],
        )
        .await?;
    Ok(())
}

/// Goes back to ours.
pub async fn forget(client: &impl GenericClient, name: &str) -> Result<()> {
    ours(name)?;
    client
        .execute("DELETE FROM auth.templates WHERE name = $1", &[&name])
        .await?;
    Ok(())
}
