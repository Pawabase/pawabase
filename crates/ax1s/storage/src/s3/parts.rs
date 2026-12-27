//! Files in parts: larger than 5 GB, or of a size that nobody knows yet.

use super::{
    Bucket,
    backend::{conditions, tried_before},
    read::{describe, info, plain_etag, when},
    send::Call,
    xml::{Done, Parts, Started, Uploads, finish},
};
use crate::{How, Info, Part, Unfinished, file::hex};
use ax1s_core::{Error, Kind, Result};
use bytes::Bytes;
use futures_util::{StreamExt, TryStreamExt, stream};
use md5::{Digest, Md5};
use reqwest::Method;
use std::time::SystemTime;

/// Part of a file that is copied.
const PIECE: u64 = 1 << 30;

impl Bucket {
    pub(super) async fn begin(&self, name: &str, how: &How) -> Result<String> {
        let mut call = describe(Call::new(Method::POST, name).query("uploads", ""), how);
        call.headers.extend(self.0.headers.iter().cloned());
        // Twice would leave one behind that nobody knows.
        call.again = false;
        let (started, _): (Started, _) = self.0.ask(&call).await?;
        Ok(started.id)
    }

    pub(super) async fn one_part(
        &self,
        name: &str,
        id: &str,
        number: u32,
        bytes: Bytes,
    ) -> Result<Part> {
        let size = bytes.len() as u64;
        let call = Call::new(Method::PUT, name)
            .query("partNumber", number.to_string())
            .query("uploadId", id)
            .body(bytes);
        let answered = self.0.send(&call).await?;
        let etag = info(name, answered.response.headers(), None).etag;
        if etag.is_empty() {
            return Err(Error::unavailable("The storage did not say what it got."));
        }
        Ok(Part { number, size, etag })
    }

    pub(super) async fn all_parts(&self, name: &str, id: &str) -> Result<Vec<Part>> {
        let mut all = Vec::new();
        let mut after = None;
        loop {
            let mut call = Call::new(Method::GET, name).query("uploadId", id);
            if let Some(after) = after {
                call = call.query("part-number-marker", after);
            }
            let (parts, _): (Parts, _) = self.0.ask(&call).await?;
            all.extend(parts.parts.into_iter().map(|part| Part {
                number: part.number,
                size: part.size,
                etag: plain_etag(&part.etag),
            }));
            match parts.next.filter(|_| parts.more && all.len() < 10_000) {
                Some(next) => after = Some(next),
                None => break,
            }
        }
        all.sort_by_key(|part| part.number);
        Ok(all)
    }

    pub(super) async fn complete(
        &self,
        name: &str,
        id: &str,
        parts: &[Part],
        how: &How,
    ) -> Result<Info> {
        if parts.is_empty() || (1..).zip(parts).any(|(number, part)| part.number != number) {
            return Err(Error::conflict("Parts are missing.").code("parts_missing"));
        }
        let call = Call::new(Method::POST, name)
            .query("uploadId", id)
            .header("content-type", "application/xml")
            .body(finish(parts));
        let done = self.0.ask::<Done>(&conditions(call, how)).await;
        let size: u64 = parts.iter().map(|part| part.size).sum();
        let there = self.about(name).await;
        match (done, there) {
            (Ok(_), Ok(there)) => Ok(there),
            (Ok((done, _)), Err(_)) => Ok(Info::new(name, size, plain_etag(&done.etag))),
            // The upload is gone, as an earlier try worked and its answer got lost.
            (Err(error), Ok(there)) if tried_before(&error) && there.etag == etag_of(parts) => {
                Ok(there)
            }
            (Err(error), _) => Err(error),
        }
    }

    pub(super) async fn abort(&self, name: &str, id: &str) -> Result {
        let call = Call::new(Method::DELETE, name).query("uploadId", id);
        match self.0.send(&call).await {
            Err(error) if error.kind() != Kind::NotFound => Err(error),
            _ => Ok(()),
        }
    }

    pub(super) async fn uploads(&self, prefix: &str) -> Result<Vec<Unfinished>> {
        let mut all = Vec::new();
        let mut after = None;
        loop {
            let mut call = Call::new(Method::GET, "").query("uploads", "");
            if !prefix.is_empty() {
                call = call.query("prefix", prefix);
            }
            if let Some((name, id)) = after {
                call = call.query("key-marker", name).query("upload-id-marker", id);
            }
            let (uploads, _): (Uploads, _) = self.0.ask(&call).await?;
            let more = uploads.more && all.len() < 100_000;
            all.extend(uploads.uploads.into_iter().map(|one| Unfinished {
                started: one.initiated.as_deref().and_then(when).unwrap_or_else(SystemTime::now),
                name: one.key,
                id: one.id,
            }));
            match (uploads.next_name, uploads.next_id) {
                (Some(name), Some(id)) if more => after = Some((name, id)),
                _ => return Ok(all),
            }
        }
    }

    /// What is larger than S3 copies at once.
    pub(super) async fn copy_in_parts(
        &self,
        there: Info,
        source: &str,
        to: &str,
        how: &How,
    ) -> Result {
        let old = How {
            content_type: there.content_type,
            cache_control: there.cache_control,
            metadata: there.metadata,
            sha256: there.sha256,
            ..How::default()
        };
        let id = self.begin(to, &old).await?;
        let size = PIECE.max(there.size.div_ceil(10_000));
        let pieces = (1..).zip((0..there.size).step_by(size as usize));
        let etag = format!("\"{}\"", there.etag);
        let parts = stream::iter(pieces).map(|(number, start): (u32, u64)| {
            let end = (start + size).min(there.size);
            let call = Call::new(Method::PUT, to)
                .query("partNumber", number.to_string())
                .query("uploadId", &id)
                .header("x-amz-copy-source", source)
                .header("x-amz-copy-source-if-match", &etag)
                .header("x-amz-copy-source-range", format!("bytes={start}-{}", end - 1));
            async move {
                let (done, _): (Done, _) = self.0.ask(&call).await?;
                Ok::<_, Error>(Part { number, size: end - start, etag: plain_etag(&done.etag) })
            }
        });
        let done = async {
            let parts: Vec<Part> = parts.buffered(8).try_collect().await?;
            self.complete(to, &id, &parts, how).await
        };
        match done.await {
            Ok(_) => Ok(()),
            Err(error) => {
                if let Err(left) = self.abort(to, &id).await {
                    tracing::warn!("parts of {to} are left, until `sweep`: {left}");
                }
                Err(error)
            }
        }
    }
}

/// What S3 calls a file that has these parts.
fn etag_of(parts: &[Part]) -> String {
    let mut sum = Md5::new();
    for part in parts {
        let digits = part.etag.as_bytes().chunks(2);
        let bytes = digits
            .map(|two| std::str::from_utf8(two).ok())
            .map(|two| u8::from_str_radix(two.unwrap_or_default(), 16).unwrap_or_default());
        sum.update(bytes.collect::<Vec<_>>());
    }
    format!("{}-{}", hex(&sum.finalize()), parts.len())
}
