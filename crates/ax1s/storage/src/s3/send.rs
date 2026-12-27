//! Asking S3, and asking again when that is safe.

use super::{
    Inner,
    keys::Credentials,
    sign::{Asked, query},
    xml::{self, Refusal},
};
use crate::{
    backend::{bad_range, changed, exists, missing, not_modified},
    file::sum,
    links::encode_path,
    memory::no_upload,
};
use ax1s_core::{Backoff, Error, Result};
use bytes::{Bytes, BytesMut};
use chrono::Utc;
use reqwest::{Method, Response};
use serde::de::DeserializeOwned;
use std::{sync::Arc, time::Duration};

/// More than this no list has.
const LONGEST: usize = 16 << 20;

/// Something to ask.
#[derive(Clone)]
pub(super) struct Call {
    pub method: Method,
    /// Of the file. Without one, it is about the bucket.
    pub name: String,
    pub query: Vec<(String, String)>,
    pub headers: Vec<(String, String)>,
    pub body: Bytes,
    /// Doing it twice does no harm.
    pub again: bool,
}

impl Call {
    pub fn new(method: Method, name: &str) -> Self {
        Self {
            method,
            name: name.into(),
            query: Vec::new(),
            headers: Vec::new(),
            body: Bytes::new(),
            again: true,
        }
    }

    pub fn query(mut self, name: &str, value: impl Into<String>) -> Self {
        self.query.push((name.into(), value.into()));
        self
    }

    pub fn header(mut self, name: &str, value: impl Into<String>) -> Self {
        self.headers.push((name.into(), value.into()));
        self
    }

    pub fn maybe(self, name: &str, value: Option<String>) -> Self {
        match value {
            Some(value) => self.header(name, value),
            None => self,
        }
    }

    pub fn body(mut self, body: impl Into<Bytes>) -> Self {
        self.body = body.into();
        self
    }
}

/// How one try went wrong.
struct Failed {
    error: Error,
    again: bool,
    ended: bool,
}

/// The answer, and how often it was asked before.
pub(super) struct Answered {
    pub response: Response,
    pub failures: u32,
}

impl Inner {
    pub(super) fn path_of(&self, name: &str) -> String {
        // The bucket itself is `/` in its own host, and `/bucket` in the path.
        match name {
            "" if self.path.is_empty() => "/".into(),
            "" => self.path.clone(),
            name => format!("{}/{}", self.path, encode_path(name)),
        }
    }

    /// Asks, and gives the answer when it is a good one.
    pub(super) async fn send(&self, call: &Call) -> Result<Answered> {
        let sum = sum(&call.body).await?;
        let wait = Backoff::new("100ms", "5s");
        let (mut failures, mut asked_for_keys) = (0, false);
        loop {
            let keys = self.keys.get().await?;
            let failed = match self.once(call, &sum, &keys).await {
                Ok(response) => return Ok(Answered { response, failures }),
                Err(failed) => failed,
            };
            if failed.ended && !asked_for_keys && self.keys.ended(&keys).await {
                asked_for_keys = true;
                continue;
            }
            failures += 1;
            if !failed.again || failures >= self.tries {
                // Whoever asks may want to know that an earlier try could have worked.
                return Err(match failures {
                    1 => failed.error,
                    _ => failed.error.details(serde_json::json!({ "tries": failures })),
                });
            }
            tracing::debug!("S3 is asked again: {}", failed.error);
            tokio::time::sleep(wait.wait(failures)).await;
        }
    }

    async fn once(
        &self,
        call: &Call,
        sum: &str,
        keys: &Arc<Credentials>,
    ) -> Result<Response, Failed> {
        let path = self.path_of(&call.name);
        let mut headers = call.headers.clone();
        headers.push(("host".into(), self.host.clone()));
        let asked = Asked {
            method: call.method.as_str(),
            path: &path,
            query: call.query.clone(),
            headers,
            region: &self.region,
        };
        let asked = asked.headers(Utc::now(), sum, keys);
        let mut url = format!("{}{path}", self.address);
        if !asked.query.is_empty() {
            url = format!("{url}?{}", query(&asked.query));
        }
        let mut request = self.client.request(call.method.clone(), url);
        for (name, value) in asked.headers.iter().filter(|(name, _)| name != "host") {
            request = request.header(name, value);
        }
        // Otherwise some want to know why it is missing.
        if !call.body.is_empty() || matches!(call.method, Method::PUT | Method::POST) {
            request = request.header("content-length", call.body.len()).body(call.body.clone());
        }
        // 50 KB in a second is slow, and still fine.
        let time = self.timeout + Duration::from_secs(call.body.len() as u64 / 50_000);
        let sent = tokio::time::timeout(time, request.send()).await;
        let response = match sent {
            Ok(Ok(response)) => response,
            Ok(Err(error)) => {
                // Nobody got it, so it can always be sent again.
                let again = call.again || error.is_connect();
                let error = Error::unavailable("The storage cannot be reached.")
                    .because(error.without_url());
                return Err(Failed { error, again, ended: false });
            }
            Err(_) => {
                let error = Error::timeout("The storage did not answer in time.");
                return Err(Failed { error, again: call.again, ended: false });
            }
        };
        if response.status().is_success() {
            return Ok(response);
        }
        Err(self.refused(call, response).await)
    }

    async fn refused(&self, call: &Call, response: Response) -> Failed {
        let status = response.status().as_u16();
        let region = response.headers().get("x-amz-bucket-region").cloned();
        let text = self.text(response).await.unwrap_or_default();
        let refusal: Refusal = xml::read(&text).unwrap_or_default();
        let code = refusal.code.as_str();
        let ended = matches!(code, "ExpiredToken" | "TokenRefreshRequired");
        // 409 is about another one who writes the same file right now.
        let later = matches!(status, 429 | 503) || code == "SlowDown";
        let again = later
            || (call.again
                && (status >= 500
                    || status == 408
                    || matches!(code, "RequestTimeout" | "ConditionalRequestConflict")));
        let error = match (status, code) {
            (404, "NoSuchUpload") => no_upload(),
            (404, "NoSuchBucket") => Error::internal(format!("There is no {:?}.", self.bucket)),
            (404, _) => missing(),
            (304, _) => not_modified(),
            (412, _) if call.headers.iter().any(|(name, _)| name == "if-none-match") => exists(),
            (412, _) => changed(),
            (416, _) => bad_range(),
            (429 | 500.., _) => Error::unavailable("The storage has a problem."),
            (400, "InvalidPart" | "InvalidPartOrder" | "EntityTooSmall") => {
                Error::conflict("Parts are missing.").code("parts_missing")
            }
            (301 | 307 | 400, _) if region.is_some() => Error::internal(format!(
                "{:?} is in the region {:?}.",
                self.bucket,
                region.and_then(|region| region.to_str().map(str::to_owned).ok())
            )),
            _ => Error::internal(format!("The storage refused with {status} {code}.")),
        };
        // The message says more, but never the keys.
        let message: String = refusal.message.chars().take(300).collect();
        let error = match message.is_empty() {
            true => error,
            false => error.because(message),
        };
        Failed { error, again, ended }
    }

    /// An answer that is a text, and never longer than a list can be.
    async fn text(&self, mut response: Response) -> Result<String> {
        let mut all = BytesMut::new();
        loop {
            let piece = tokio::time::timeout(self.timeout, response.chunk()).await;
            let piece = piece.map_err(|_| Error::timeout("The storage did not go on."))?;
            let piece = piece.map_err(|error| {
                Error::unavailable("The storage stopped too early.").because(error.without_url())
            })?;
            let Some(piece) = piece else { break };
            if all.len() + piece.len() > LONGEST {
                return Err(Error::unavailable("The storage said too much."));
            }
            all.extend_from_slice(&piece);
        }
        Ok(String::from_utf8_lossy(&all).into_owned())
    }

    /// Asks for an answer in XML. Long work begins its answer with 200 before it is done, and can
    /// still say that it failed.
    pub(super) async fn ask<T: DeserializeOwned>(&self, call: &Call) -> Result<(T, u32)> {
        let mut failures = 0;
        loop {
            let answered = self.send(call).await?;
            failures += answered.failures;
            let error = match self.text(answered.response).await {
                Ok(text) => match xml::read::<Refusal>(&text) {
                    Some(refusal) => Error::unavailable("The storage has a problem.")
                        .because(format!("{}: {}", refusal.code, refusal.message)),
                    None => {
                        let read = xml::read(&text);
                        return read.map(|read| (read, failures)).ok_or_else(|| {
                            Error::unavailable("The storage said something we do not understand.")
                        });
                    }
                },
                Err(error) => error,
            };
            failures += 1;
            if !call.again || failures >= self.tries {
                return Err(error.details(serde_json::json!({ "tries": failures + 1 })));
            }
            tokio::time::sleep(Backoff::new("100ms", "5s").wait(failures)).await;
        }
    }
}
