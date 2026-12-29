//! Whether a password is in a list of leaked ones.
//!
//! Asks Have I Been Pwned's range service. Only the first five characters of the password's SHA-1
//! leave the server: about a thousand passwords share them, and the comparing is done here.

use std::time::Duration;

use sha1::{Digest, Sha1};

use crate::engine::{net, settings::Settings};

/// Nobody waits longer than this to choose a password.
const PATIENCE: Duration = Duration::from_secs(3);

/// Whoever knows the leaked ones.
pub struct Leaks {
    http: reqwest::Client,
    url: String,
}

impl Leaks {
    pub fn new(settings: &Settings) -> Self {
        // An admin of the server names the address, so it may be a copy in their own network.
        Self {
            http: net::public_client(true, PATIENCE),
            url: settings.leaked_passwords_url.clone(),
        }
    }

    /// Whether others already know this password. When the service does not answer it counts as
    /// not known: a service that is down must not keep everyone from signing up.
    pub async fn has(&self, password: &str) -> bool {
        let hash = hex::encode_upper(Sha1::digest(password.as_bytes()));
        let (start, rest) = hash.split_at(5);
        match self.range(start).await {
            Ok(found) => found.lines().any(|line| {
                // with padding, some lines are made up and counted as 0
                line.trim().split_once(':').is_some_and(|(end, times)| {
                    end.eq_ignore_ascii_case(rest) && times.trim() != "0"
                })
            }),
            Err(error) => {
                tracing::warn!(%error, "leaked passwords could not be asked for");
                false
            }
        }
    }

    async fn range(&self, start: &str) -> reqwest::Result<String> {
        self.http
            .get(format!("{}/range/{start}", self.url))
            .header("add-padding", "true")
            .send()
            .await?
            .error_for_status()?
            .text()
            .await
    }
}
