//! An admin's own emails, in `auth.templates`.

use crate::engine::Result;
use ax1s_db::{Executor, Record, sql};
use serde_json::{Value, json};

use super::{
    fill::{Template, used},
    ours::ours,
};
use crate::auth::service::unprocessable;

/// The email to send, and whether an admin changed it.
pub async fn load(db: &dyn Executor, name: &str) -> Result<(Template, bool)> {
    let ours = ours(name)?;
    Ok(
        match db
            .maybe::<Record>(sql!(
                "SELECT subject, text, html FROM auth.templates WHERE name = {name}"
            ))
            .await?
        {
            Some(row) => {
                (Template { subject: row.get(0), text: row.get(1), html: row.get(2) }, true)
            }
            None => (ours.template(), false),
        },
    )
}

/// One email as Studio shows it, next to what it may use and what we wrote.
pub async fn view(db: &dyn Executor, name: &str) -> Result<Value> {
    let (template, changed) = load(db, name).await?;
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
pub async fn save(db: &dyn Executor, name: &str, template: &Template) -> Result<()> {
    let ours = ours(name)?;
    if template.subject.trim().is_empty()
        || template.subject.len() > 300
        || template.subject.contains(['\r', '\n'])
    {
        return Err(unprocessable("The subject is one line of at most 300 characters."));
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
    db
        .run(sql!("INSERT INTO auth.templates (name, subject, text, html) \
                VALUES ({name}, {template.subject}, {template.text}, {template.html}) ON CONFLICT (name) \
                DO UPDATE SET subject = excluded.subject, text = excluded.text, \
                html = excluded.html, updated_at = now()"))
        .await?;
    Ok(())
}

/// Goes back to ours.
pub async fn forget(db: &dyn Executor, name: &str) -> Result<()> {
    ours(name)?;
    db.run(sql!("DELETE FROM auth.templates WHERE name = {name}")).await?;
    Ok(())
}
