//! Asking other services.

use ax1s_core::{Error, Result};
use reqwest::{Client, RequestBuilder, redirect::Policy};
use serde::de::DeserializeOwned;
use std::time::Duration;

/// A client that waits ten seconds, reads at most a megabyte, and goes nowhere else when told to.
#[derive(Clone)]
pub(crate) struct Web(pub Client);

const MOST: usize = 1 << 20;

/// Secrets only go over HTTPS, or stay on this computer.
pub(crate) fn safe(url: &str) -> Result {
    let parsed = reqwest::Url::parse(url)
        .map_err(|error| Error::internal(format!("{url:?} is no address.")).because(error))?;
    let local = matches!(parsed.host_str(), Some("localhost" | "127.0.0.1" | "[::1]"));
    match parsed.scheme() {
        "https" => Ok(()),
        "http" if local => Ok(()),
        _ => Err(Error::internal(format!("{url} has to begin with https://."))),
    }
}

impl Web {
    pub fn new() -> Result<Self> {
        let client = Client::builder()
            .timeout(Duration::from_secs(10))
            .redirect(Policy::none())
            .user_agent("ax1s-auth");
        Ok(Self(client.build()?))
    }

    pub async fn get<T: DeserializeOwned>(&self, url: &str) -> Result<T> {
        safe(url)?;
        Self::json(self.0.get(url)).await
    }

    /// Sends it, and reads the JSON of the answer.
    pub async fn json<T: DeserializeOwned>(request: RequestBuilder) -> Result<T> {
        let failed = |error: reqwest::Error| {
            Error::unavailable("The other service did not answer.")
                .code("provider_failed")
                .because(error.without_url())
        };
        let request = request.header("accept", "application/json");
        let mut answer = request.send().await.map_err(failed)?;
        let mut body = Vec::new();
        while let Some(chunk) = answer.chunk().await.map_err(failed)? {
            if body.len() + chunk.len() > MOST {
                return Err(Error::unavailable("The other service said too much."));
            }
            body.extend_from_slice(&chunk);
        }
        if !answer.status().is_success() {
            let text: String = String::from_utf8_lossy(&body).chars().take(500).collect();
            tracing::warn!("another service refused with {}: {text}", answer.status());
            return Err(Error::unauthorized("The other service refused. Try again.")
                .code("provider_refused"));
        }
        serde_json::from_slice(&body).map_err(|error| {
            Error::unavailable("The other service said something that we do not understand.")
                .code("provider_failed")
                .because(error)
        })
    }
}
