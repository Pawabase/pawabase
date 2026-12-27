//! The `mail.messages` table: the log and the queue in one. A message is written here before
//! anything is sent, so a crash never loses one without a trace.

use crate::engine::{Error, Result};
use ax1s_db::{Executor, sql};
use chrono::{DateTime, Utc};
use serde_json::json;

use super::model::Message;

/// A message as the API shows it. Attachments are listed without their contents, which can be
/// megabytes.
pub const ROW: &str = "jsonb_build_object('id', id, 'to', \"to\", 'subject', subject, 'template', \
    template, 'source', source, 'status', status, 'from_email', from_email, \
    'reply_to', reply_to, 'cc', cc, 'bcc', bcc, 'message_id', message_id, \
    'error', error, 'provider_response', provider_response, 'attempts', attempts, \
    'retry_of', retry_of, 'scheduled_at', scheduled_at, 'sent_at', sent_at, \
    'created_at', created_at, 'updated_at', updated_at, 'attachments', \
    (SELECT coalesce(jsonb_agg(a - 'content'), '[]') FROM \
    jsonb_array_elements(coalesce(attachments, '[]')) a))";

/// Writes a message down with a first status.
///
/// `contents` is false for sign-in mail: its text holds a link or a code that opens an account, and
/// must not be readable in the log. Called again with the same id (another try), it only counts the
/// attempt.
pub async fn write_down(
    db: &dyn Executor,
    message: &Message,
    status: &str,
    at: Option<DateTime<Utc>>,
    contents: bool,
) -> Result<()> {
    let parcel = &message.parcel;
    let list = |l: &Vec<String>| (!l.is_empty()).then(|| l.clone());
    let (html, text) = if contents { (&parcel.html, &parcel.text) } else { (&None, &None) };
    let files = (!parcel.attachments.is_empty()).then(|| json!(parcel.attachments));
    db
        .run(sql!("INSERT INTO mail.messages (id, \"to\", subject, template, source, status, \
                from_email, reply_to, cc, bcc, html, \"text\", data, attachments, retry_of, \
                scheduled_at, attempts) VALUES ({parcel.id}, {parcel.to}, {parcel.subject}, {message.template}, {message.source}, {status}, {parcel.from}, {parcel.reply_to}, {list(&parcel.cc)}, {list(&parcel.bcc)}, {html}, \
                {text}, {message.data}, {files}, {message.retry_of}, {at}, CASE WHEN {status} = 'sending' THEN 1 ELSE 0 END) \
                ON CONFLICT (id) DO UPDATE SET status = 'sending', \
                attempts = mail.messages.attempts + 1, updated_at = now()"))
        .await?;
    Ok(())
}

/// The answer when an id names no message.
pub fn gone() -> Error {
    Error::not_found("There is no such message.")
}
