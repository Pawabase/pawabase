//! From a request to a message that is ready to go.
//!
//! Everything that can be refused is refused here, before anything is written down: addresses, the
//! template, the size of attachments.

use axum::http::StatusCode;
use base64::Engine;
use kernel::{App, Error, Result};
use serde_json::json;

use super::model::{Body, Message, To, some};
use crate::{provider::Parcel, templates};

/// Attachments of one message, together and decoded.
const MOST_FILES: usize = 10 << 20;

/// Checks a request and fills in its template.
///
/// The template is filled in now and not when the message leaves, so one that waits goes out as it
/// was when it was asked for, even if the template changes in the meantime.
///
/// Refuses: nobody to send to, more than 100 people, an address that is not one, an empty message,
/// attachments that are not base64 or are too large.
pub async fn compose(app: &App, body: Body, source: &str) -> Result<Message> {
    let to: Vec<String> = match body.to {
        To::One(to) => vec![to],
        To::Many(all) => all,
    }
    .into_iter()
    .map(|t| t.trim().to_owned())
    .filter(|t| !t.is_empty())
    .collect();
    if to.is_empty() {
        return Err(Error::invalid("A message needs somebody to go to."));
    }
    if to.len() + body.cc.len() + body.bcc.len() > 100 {
        return Err(Error::invalid("A message goes to 100 people at most."));
    }
    for address in to
        .iter()
        .chain(&body.cc)
        .chain(&body.bcc)
        .chain(&some(body.from_email.clone()))
        .chain(&some(body.reply_to.clone()))
    {
        if address.parse::<lettre::message::Mailbox>().is_err() {
            return Err(Error::invalid(format!(
                "\"{address}\" is not an email address."
            )));
        }
    }
    let (mut subject, mut html, mut text) = (
        body.subject.unwrap_or_default(),
        body.html.filter(|h| !h.is_empty()),
        body.text.filter(|t| !t.is_empty()),
    );
    let template = some(body.template);
    if let Some(name) = &template {
        let (s, h, t) =
            templates::filled(app, name, body.data.as_ref().unwrap_or(&json!({}))).await?;
        if subject.is_empty() {
            subject = s;
        }
        html = html.or(h.filter(|h| !h.is_empty()));
        text = text.or(t.filter(|t| !t.is_empty()));
    }
    if html.is_none() && text.is_none() {
        return Err(Error::invalid(
            "A message needs a text, HTML or a template.",
        ));
    }
    let mut size = 0;
    let mut attachments = body.attachments;
    for file in &mut attachments {
        file.size = base64::engine::general_purpose::STANDARD
            .decode(&file.content)
            .map_err(|_| {
                Error::invalid(format!(
                    "The attachment \"{}\" is not base64.",
                    file.filename
                ))
            })?
            .len();
        if file.content_type.is_empty() {
            file.content_type = "application/octet-stream".into();
        }
        size += file.size;
    }
    if size > MOST_FILES {
        return Err(Error::new(
            StatusCode::PAYLOAD_TOO_LARGE,
            "too_large",
            "Attachments can have 10 MB together.",
        ));
    }
    Ok(Message {
        parcel: Parcel {
            id: kernel::id(),
            to,
            subject,
            html,
            text,
            from: some(body.from_email),
            reply_to: some(body.reply_to),
            cc: body.cc,
            bcc: body.bcc,
            attachments,
        },
        template,
        source: source.chars().take(32).collect(),
        data: body.data,
        retry_of: None,
    })
}
