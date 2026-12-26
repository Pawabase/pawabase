//! Email, as every part may send it. The `mail` part does the sending.

use std::sync::Arc;
use crate::App;

pub struct Letter {
    pub subject: String, pub text: String, pub html: Option<String>,
    /// The same letter tried again has the same one.
    pub key: String,
    /// Which part it is from, and what it is.
    pub source: &'static str, pub what: String,
}
/// Why it was not sent, and whether trying again may help.
pub type Refusal = (String, bool);
#[async_trait::async_trait]
pub trait Mailer: Send + Sync {
    fn ready(&self) -> bool;
    /// Gives back whether it went out: without anywhere to send it, it is only written down.
    async fn send(&self, to: &str, letter: Letter) -> Result<bool, Refusal>;
}
pub struct Post(pub Arc<dyn Mailer>);
impl App {
    pub fn can_mail(&self) -> bool { self.shared::<Post>().is_some_and(|p| p.0.ready()) }
    pub async fn mail(&self, to: &str, letter: Letter) -> Result<bool, Refusal> { match self.shared::<Post>() { Some(post) => post.0.send(to, letter).await, None => Ok(false) } }
}
