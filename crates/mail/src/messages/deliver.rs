//! Handing messages to the provider, and writing down what came of it.
//!
//! Three ways in: [`at_once`] for a person who waits for the answer, [`queue`] for everything else,
//! and the kernel's `Mailer` for mail from other parts of the server.

use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use kernel::{
    App, Error, Result,
    jobs::{Jobs, NewJob},
    post::{Letter, Mailer, Refusal},
};
use serde_json::{Value, json};

use super::{model::Message, store::write_down};
use crate::{provider::Parcel, state::Mail};

/// How often the queue tries a message before it counts as failed.
const TRIES: i32 = 3;

impl Mail {
    /// Tries a message once and records the outcome.
    ///
    /// `last` says that nobody will try again, so a passing failure is final too. The outer result
    /// is about our own database; the inner one is what the provider said, and whether another try
    /// could help.
    pub async fn attempt(
        &self,
        app: &App,
        parcel: &Parcel,
        last: bool,
    ) -> Result<std::result::Result<bool, Refusal>> {
        let began = std::time::Instant::now();
        let got = self.provider.load_full().deliver(parcel).await;
        kernel::trace::span("mail", "send", began, got.is_ok());
        let client = app.db().await?;
        Ok(match got {
            Ok(taken) => {
                client
                    .execute(
                        "UPDATE mail.messages SET status = $2, message_id = $3, \
                            provider_response = $4, error = NULL, sent_at = CASE WHEN $2 = \
                            'sent' THEN now() END, updated_at = now() \
                            WHERE id = $1",
                        &[
                            &parcel.id,
                            &if taken.sent { "sent" } else { "suppressed" },
                            &taken.id,
                            &taken.said,
                        ],
                    )
                    .await?;
                Ok(taken.sent)
            }
            Err((error, again)) => {
                let over = last || !again;
                client
                    .execute(
                        "UPDATE mail.messages SET status = $2, error = $3, \
                            updated_at = now() WHERE id = $1",
                        &[&parcel.id, &if over { "failed" } else { "queued" }, &error],
                    )
                    .await?;
                if over {
                    tracing::warn!(id = parcel.id, error, "an email was not sent");
                }
                Err((error, again))
            }
        })
    }
}

/// What other parts of the server send through, sign-in above all.
///
/// Such a letter is tried again by whoever sends it, and is kept without its words. A sign-in code
/// is part of its subject as well, so the digits are hidden there.
#[async_trait::async_trait]
impl Mailer for Mail {
    fn ready(&self) -> bool {
        self.provider.load().ready()
    }
    async fn send(&self, to: &str, letter: Letter) -> std::result::Result<bool, Refusal> {
        let failed = |e: Error| (e.message, true);
        let app = self
            .app
            .upgrade()
            .ok_or_else(|| ("The server is stopping.".to_owned(), true))?;
        if !self.ready() && std::env::var("PAWABASE_ENV").is_ok_and(|v| v == "development") {
            tracing::info!(
                to,
                subject = letter.subject,
                text = letter.text,
                "there is no mail provider; this would have been sent"
            );
        }
        let message = Message {
            parcel: Parcel {
                id: letter.key,
                to: vec![to.to_owned()],
                subject: letter.subject,
                html: letter.html,
                text: Some(letter.text),
                ..Default::default()
            },
            source: letter.source.into(),
            data: Some(json!({"what": letter.what})),
            ..Default::default()
        };
        // the subject of a code's email has the code in it
        let mut shown = Message {
            parcel: Parcel {
                html: None,
                text: None,
                ..message.parcel.clone()
            },
            source: message.source.clone(),
            data: message.data.clone(),
            ..Default::default()
        };
        if letter.what.ends_with("code") {
            shown.parcel.subject = shown
                .parcel
                .subject
                .chars()
                .map(|c| if c.is_ascii_digit() { '•' } else { c })
                .collect();
        }
        write_down(
            &app.db().await.map_err(failed)?,
            &shown,
            "sending",
            None,
            false,
        )
        .await
        .map_err(failed)?;
        self.attempt(&app, &message.parcel, false)
            .await
            .map_err(failed)?
    }
}

/// Writes a message down and queues it in one transaction: neither exists without the other. With a
/// time in the future it waits until then.
pub async fn queue(
    app: &App,
    message: &Message,
    at: Option<DateTime<Utc>>,
) -> Result<&'static str> {
    let at = at.filter(|at| *at > Utc::now());
    let status = if at.is_some() { "scheduled" } else { "queued" };
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    write_down(&tx, message, status, at, true).await?;
    Jobs::enqueue(
        &tx,
        &NewJob {
            due_at: at,
            max_attempts: TRIES,
            started_by: message.source.clone(),
            ..NewJob::new(
                "mail",
                message.parcel.to[0].clone(),
                json!({"message": message.parcel.id}),
            )
        },
    )
    .await?;
    tx.commit().await?;
    app.jobs.wake();
    Ok(status)
}

/// Sends now and answers with the outcome. A refusal by the provider becomes a 502 with the
/// provider's own words.
pub async fn at_once(app: &App, mail: &Mail, message: &Message) -> Result<Value> {
    write_down(&app.db().await?, message, "sending", None, true).await?;
    match mail.attempt(app, &message.parcel, true).await? {
        Ok(sent) => Ok(json!({
            "id": message.parcel.id,
            "suppressed": !sent,
            "to": message.parcel.to,
        })),
        Err((error, _)) => Err(Error::new(StatusCode::BAD_GATEWAY, "email_failed", error)),
    }
}
