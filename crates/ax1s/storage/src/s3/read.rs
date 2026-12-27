//! Reading a file, and going on where it stopped.

use super::{Bucket, send::Call};
use crate::{
    File, How, Info,
    backend::{Ask, bad_range, changed, not_modified},
};
use ax1s_core::{ByteRange, Error, Result};
use base64::{Engine, engine::general_purpose::STANDARD};
use bytes::Bytes;
use chrono::DateTime;
use futures_util::{Stream, stream};
use percent_encoding::percent_decode_str;
use reqwest::{Method, Response, header::HeaderMap};
use std::time::SystemTime;

/// Our own metadata, which nobody sees.
pub(super) const SUM: &str = "x-amz-meta-ax1s-sha256";
const META: &str = "x-amz-meta-";

/// What is written along with a file.
pub(super) fn describe(mut call: Call, how: &How) -> Call {
    let kind = how.content_type.clone();
    call = call.maybe("content-type", kind).maybe("cache-control", how.cache_control.clone());
    for (name, value) in &how.metadata {
        // Headers are plain letters. This is how mail says other ones, and S3 knows it.
        let plain = value.is_ascii() && !value.starts_with("=?");
        let text = match plain {
            true => value.clone(),
            false => format!("=?UTF-8?B?{}?=", STANDARD.encode(value)),
        };
        call = call.header(&format!("{META}{name}"), text);
    }
    call.maybe(SUM, how.sha256.clone())
}

pub(super) fn plain_etag(text: &str) -> String {
    text.trim_start_matches("W/").trim_matches('"').into()
}

fn meaning(value: &str) -> String {
    let inside = value.get(..10).filter(|start| start.eq_ignore_ascii_case("=?UTF-8?B?"));
    inside
        .and_then(|_| STANDARD.decode(value[10..].strip_suffix("?=")?).ok())
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .unwrap_or_else(|| value.into())
}

pub(super) fn when(text: &str) -> Option<SystemTime> {
    let time = DateTime::parse_from_rfc3339(text).or_else(|_| DateTime::parse_from_rfc2822(text));
    time.ok().map(Into::into)
}

/// What the headers say about a file. `size` when it is not the length of what comes.
pub(super) fn info(name: &str, headers: &HeaderMap, size: Option<u64>) -> Info {
    let text = |name: &str| headers.get(name).and_then(|v| v.to_str().ok()).map(str::to_owned);
    let long = || text("content-length").and_then(|long| long.parse().ok()).unwrap_or_default();
    let etag = plain_etag(&text("etag").unwrap_or_default());
    let mut info = Info::new(name, size.unwrap_or_else(long), etag);
    info.modified =
        text("last-modified").and_then(|time| when(&time)).unwrap_or(SystemTime::UNIX_EPOCH);
    info.content_type = text("content-type");
    info.cache_control = text("cache-control");
    info.sha256 = text(SUM);
    for (key, value) in headers {
        if let Some(own) = key.as_str().strip_prefix(META)
            && !own.starts_with("ax1s-")
        {
            info.metadata.insert(own.into(), meaning(&String::from_utf8_lossy(value.as_bytes())));
        }
    }
    info
}

/// `bytes 0-9/100`
fn part_of(headers: &HeaderMap) -> Option<(u64, u64, u64)> {
    let text = headers.get("content-range")?.to_str().ok()?.strip_prefix("bytes ")?;
    let (range, size) = text.split_once('/')?;
    let (first, last) = range.split_once('-')?;
    Some((first.parse().ok()?, last.parse().ok()?, size.parse().ok()?))
}

struct Reading {
    bucket: Bucket,
    name: String,
    etag: String,
    response: Option<Response>,
    at: u64,
    end: u64,
    failures: u32,
}

impl Bucket {
    pub(super) async fn open(&self, name: &str, ask: &Ask) -> Result<File> {
        if ask.range == Some(ByteRange::Last(0)) {
            return Err(bad_range());
        }
        let quoted = |etag: &String| format!("\"{etag}\"");
        let call = Call::new(Method::GET, name)
            .maybe("range", ask.range.map(|range| range.to_string()))
            .maybe("if-match", ask.only_if.as_ref().map(quoted))
            .maybe("if-none-match", ask.unless.as_ref().map(quoted));
        let response = self.0.send(&call).await?.response;
        let part = part_of(response.headers()).filter(|_| response.status().as_u16() == 206);
        let info = info(name, response.headers(), part.map(|(.., size)| size));
        // Not every storage looks at these itself.
        if ask.only_if.as_ref().is_some_and(|etag| *etag != info.etag) {
            return Err(changed());
        }
        if ask.unless.as_ref() == Some(&info.etag) {
            return Err(not_modified());
        }
        let range = part.map_or(0..info.size, |(first, last, _)| first..last + 1);
        let reading = Reading {
            bucket: self.clone(),
            name: name.into(),
            etag: info.etag.clone(),
            response: Some(response),
            at: range.start,
            end: range.end,
            failures: 0,
        };
        Ok(File::new(info, range, reading.pieces()))
    }
}

impl Reading {
    fn pieces(self) -> impl Stream<Item = Result<Bytes>> + Send {
        stream::try_unfold(self, async |mut reading| {
            let piece = reading.next().await?;
            Ok(piece.map(|piece| (piece, reading)))
        })
    }

    async fn next(&mut self) -> Result<Option<Bytes>> {
        while self.at < self.end {
            let error = match self.piece().await {
                Ok(Some(piece)) if !piece.is_empty() => {
                    self.at += piece.len() as u64;
                    self.failures = 0;
                    return Ok(Some(piece));
                }
                Ok(Some(_)) => continue,
                Ok(None) => Error::unavailable("The storage stopped too early."),
                Err(error) => error,
            };
            self.response = None;
            self.failures = self.failures.saturating_add(1);
            if self.failures >= self.bucket.0.tries {
                return Err(error);
            }
        }
        Ok(None)
    }

    async fn piece(&mut self) -> Result<Option<Bytes>> {
        if self.response.is_none() {
            // From where it stopped, and only of the same file.
            let range = ByteRange::Between(self.at, self.end - 1).to_string();
            let call = Call::new(Method::GET, &self.name)
                .header("range", range)
                .header("if-match", format!("\"{}\"", self.etag));
            let response = self.bucket.0.send(&call).await?.response;
            if part_of(response.headers()).is_none_or(|(first, ..)| first != self.at) {
                return Err(Error::unavailable("The storage gave another part."));
            }
            if info("", response.headers(), None).etag != self.etag {
                self.failures = u32::MAX - 1; // Never again.
                return Err(changed());
            }
            self.response = Some(response);
        }
        let response = self.response.as_mut().expect("it was just asked for");
        let time = self.bucket.0.timeout;
        match tokio::time::timeout(time, response.chunk()).await {
            Ok(Ok(piece)) => Ok(piece),
            Ok(Err(error)) => {
                Err(Error::unavailable("The storage stopped too early.")
                    .because(error.without_url()))
            }
            Err(_) => Err(Error::timeout("The storage did not go on.")),
        }
    }
}

/// Names in a list, when they are written as in an address.
pub(super) fn name_in(text: String, encoded: bool) -> String {
    match encoded {
        true => percent_decode_str(&text.replace('+', " ")).decode_utf8_lossy().into_owned(),
        false => text,
    }
}
