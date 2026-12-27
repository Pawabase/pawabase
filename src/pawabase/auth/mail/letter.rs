//! A mail that is written and ready to go.

/// One mail. `what` says which of ours it is, for the log.
pub struct Letter {
    pub what: String,
    pub subject: String,
    pub text: String,
    pub html: String,
}

impl Letter {
    /// As the mail part takes it. `key`: one letter, however often it is tried.
    pub fn sealed(self, key: &str) -> crate::engine::post::Letter {
        crate::engine::post::Letter {
            subject: self.subject,
            text: self.text,
            html: Some(self.html),
            key: key.into(),
            source: "auth",
            what: self.what,
        }
    }
}
