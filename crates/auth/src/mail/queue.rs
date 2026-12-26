//! Asking for a mail to be sent.
//!
//! The queue only holds what a mail is about, never a link or a code. Those are made when it is
//! written.

use std::time::Duration;

use deadpool_postgres::GenericClient;
use kernel::{
    Result,
    jobs::{Jobs, NewJob},
};
use serde_json::{Value, json};

use crate::{config::Settings, jobs::QUEUE, service::Svc};

impl Svc {
    /// Queues one of our own mails. `about` says who and what for; whether there is anyone to write
    /// to is found out later, where nobody can time it.
    pub async fn queue_mail(
        &self,
        client: &impl GenericClient,
        what: &str,
        to: &str,
        about: Value,
    ) -> Result<()> {
        let mut payload = about;
        payload["what"] = json!(what);
        Jobs::enqueue(
            client,
            &NewJob {
                started_by: "auth".into(),
                ..NewJob::new(QUEUE, to, payload)
            },
        )
        .await?;
        self.app.jobs.wake();
        Ok(())
    }
}

/// The answer to everyone who asks for a mail, whoever they are.
pub fn on_its_way() -> Value {
    json!({
        "sent": true,
        "message": "If that address can be used here, a mail is on its way.",
    })
}

/// So many mails to one address in an hour, whether or not it is someone's.
pub fn not_too_many(svc: &Svc, to: &str) -> Result<()> {
    svc.most("mail", to, 10, Duration::from_secs(3600))
}

/// Whether people have to confirm their address before they get in.
pub fn must_confirm(svc: &Svc, settings: &Settings) -> bool {
    settings.verification_required(svc)
}
