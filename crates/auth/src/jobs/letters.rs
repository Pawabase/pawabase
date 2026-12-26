//! The worker that writes our mails and hands them to the mail part.

use std::sync::Arc;

use kernel::{
    App,
    jobs::{Handler, Job, Outcome},
};
use serde_json::json;

use crate::service::{Auth, Svc};

/// The queue's name for our mails.
pub const QUEUE: &str = "auth_mail";

/// Takes one mail from the queue at a time. A refusal that will not change is not tried again.
struct Letters(Arc<Auth>);

#[async_trait::async_trait]
impl Handler for Letters {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        let svc = Svc {
            app: app.clone(),
            auth: self.0.clone(),
        };
        match svc.write(&job.target, &job.payload).await {
            Ok(Some(letter)) => match app.mail(&job.target, letter.sealed(&job.id)).await {
                Ok(sent) => Outcome::done(Some(json!({"sent": sent}))),
                Err((error, again)) => Outcome {
                    give_up: !again,
                    ..Outcome::failed(error)
                },
            },
            Ok(None) => Outcome::done(None),
            Err(error) => Outcome::failed(error.message),
        }
    }
}

/// Has the job queue bring our mails here.
pub fn send_letters(app: &Arc<App>, auth: &Arc<Auth>) {
    app.jobs.handle(QUEUE, Letters(auth.clone()));
}
