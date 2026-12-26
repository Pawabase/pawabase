//! The worker for queued and scheduled messages, run by the kernel's job queue.

use std::sync::Arc;

use kernel::{
    App, Error, Result,
    jobs::{Handler, Job, Outcome},
    post::Refusal,
};
use serde_json::json;

use crate::{
    messages::{Message, write_down},
    provider::Parcel,
    state::Mail,
};

/// A message whose turn it is.
///
/// A job names a message that is written down already. Jobs from other parts may carry the letter
/// itself instead; it is written down on the first try.
pub struct Queued(pub Arc<Mail>);

#[async_trait::async_trait]
impl Handler for Queued {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        let work = async {
            let client = app.db().await?;
            let id = match job.payload["message"].as_str() {
                Some(id) => id.to_owned(),
                // from another part: written down now
                None => {
                    let word = |name: &str| job.payload[name].as_str().map(str::to_owned);
                    let message = Message {
                        parcel: Parcel {
                            id: job.id.clone(),
                            to: vec![job.target.clone()],
                            subject: word("subject").unwrap_or_default(),
                            html: word("html"),
                            text: word("text"),
                            ..Default::default()
                        },
                        source: job.started_by.clone(),
                        ..Default::default()
                    };
                    if job.attempt == 1 {
                        write_down(&client, &message, "queued", None, true).await?;
                    }
                    job.id.clone()
                }
            };
            // cancelled meanwhile, or sent by a server that died before it could say so
            let Some(row) = client
                .query_opt(
                    "UPDATE mail.messages SET status = 'sending', \
                        attempts = attempts + 1, updated_at = now() \
                        WHERE id = $1 AND status IN ('queued', 'scheduled', 'sending') \
                        RETURNING \"to\", subject, html, \"text\", from_email, reply_to, \
                        coalesce(cc, '{}'), coalesce(bcc, '{}'), coalesce(attachments, \
                        '[]')",
                    &[&id],
                )
                .await?
            else {
                return Ok(Ok(false));
            };
            drop(client);
            let parcel = Parcel {
                id,
                to: row.get(0),
                subject: row.get(1),
                html: row.get(2),
                text: row.get(3),
                from: row.get(4),
                reply_to: row.get(5),
                cc: row.get(6),
                bcc: row.get(7),
                attachments: serde_json::from_value(row.get(8)).map_err(Error::internal)?,
            };
            self.0
                .attempt(app, &parcel, job.attempt >= job.max_attempts)
                .await
        };
        let got: Result<std::result::Result<bool, Refusal>> = work.await;
        match got {
            Ok(Ok(sent)) => Outcome::done(Some(json!({"sent": sent}))),
            Ok(Err((error, again))) => Outcome {
                give_up: !again,
                ..Outcome::failed(error)
            },
            Err(error) => Outcome::failed(error.message),
        }
    }
}
