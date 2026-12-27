//! Email, as every part may send it. The `mail` part does the sending.
//!
//! This is how parts use each other without knowing each other: the engine says what a [`Mailer`]
//! is, `mail` shares one with [`App::share`], and others call [`App::mail`].

use std::sync::Arc;

use crate::engine::App;

pub struct Letter {
    pub subject: String,
    pub text: String,
    pub html: Option<String>,
    /// The same letter tried again has the same one.
    pub key: String,
    /// Which part it is from.
    pub source: &'static str,
    /// What it is, for the list of what was sent.
    pub what: String,
}

/// Why it was not sent, and whether trying again may help.
pub type Refusal = (String, bool);

#[async_trait::async_trait]
pub trait Mailer: Send + Sync {
    /// Whether there is anywhere to send with.
    fn ready(&self) -> bool;

    /// Gives back whether it went out: without anywhere to send it, it is only written down.
    async fn send(&self, to: &str, letter: Letter) -> Result<bool, Refusal>;
}

/// The project's mailer, as `mail` shares it.
pub struct Post(pub Arc<dyn Mailer>);

impl App {
    pub fn can_mail(&self) -> bool {
        self.shared::<Post>().is_some_and(|post| post.0.ready())
    }

    /// Sends a letter now. `false`: it did not go out, because this project cannot send any.
    pub async fn mail(&self, to: &str, letter: Letter) -> Result<bool, Refusal> {
        match self.shared::<Post>() {
            Some(post) => post.0.send(to, letter).await,
            None => Ok(false),
        }
    }
}
