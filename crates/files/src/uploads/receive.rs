//! From the request to the finished file: reading, checking, storing, and at last giving it its
//! name.

use std::{
    sync::{Arc, atomic::Ordering},
    time::Duration,
};

use axum::{
    extract::{FromRequest, Multipart, Request},
    http::{HeaderMap, StatusCode, header},
};
use bytes::Bytes;
use futures::{Stream, StreamExt};
use kernel::{Error, Result};
use serde_json::Value;
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;

use crate::{
    objects::{model::Object, sniff},
    state::Files,
    uploads::{
        arriving::Arriving,
        rules::{Arrived, Upload},
    },
};

/// A header as text, if it is there and is text.
pub(crate) fn header_text(headers: &HeaderMap, name: impl header::AsHeaderName) -> Option<String> {
    headers.get(name)?.to_str().ok().map(str::to_owned)
}

/// The most bytes of metadata a file can have. It comes back in a header, and those are small.
const MOST_METADATA: usize = 2048;

/// The app's own notes about a file, sent as JSON in `x-pawabase-metadata`.
pub(crate) fn metadata_header(headers: &HeaderMap) -> Result<Option<Value>> {
    let Some(raw) = headers.get("x-pawabase-metadata") else {
        return Ok(None);
    };
    if raw.len() > MOST_METADATA {
        return Err(Error::invalid(
            "A file's metadata can have 2048 bytes at most.",
        ));
    }
    serde_json::from_slice::<Value>(raw.as_bytes())
        .ok()
        .filter(Value::is_object)
        .map(Some)
        .ok_or_else(|| Error::invalid("The header x-pawabase-metadata takes a JSON object."))
}

/// Nothing takes longer than this to arrive.
const LONGEST_UPLOAD: Duration = Duration::from_secs(86_400);

impl Files {
    /// Takes the file out of a request: its body, or the one file of a form.
    pub async fn take(self: &Arc<Self>, upload: Upload<'_>, request: Request) -> Result<Object> {
        let kind = header_text(request.headers(), header::CONTENT_TYPE).unwrap_or_default();
        if !kind.to_ascii_lowercase().starts_with("multipart/form-data") {
            if let Some(length) = header_text(request.headers(), header::CONTENT_LENGTH)
                .and_then(|l| l.parse::<u64>().ok())
            {
                upload.fits(length)?;
            }
            return self
                .upload(upload, &kind, request.into_body().into_data_stream())
                .await;
        }
        let bad = |_| Error::invalid("The form could not be read.");
        let mut form = Multipart::from_request(request, &())
            .await
            .map_err(|_| Error::invalid("The form could not be read."))?;
        while let Some(field) = form.next_field().await.map_err(bad)? {
            if field.name() == Some("file") || field.file_name().is_some() {
                let kind = field.content_type().unwrap_or_default().to_owned();
                return self.upload(upload, &kind, field).await;
            }
        }
        Err(Error::invalid(
            "The form has no file in it. Send it as the field \"file\".",
        ))
    }
}

impl Files {
    /// Takes a whole file: waits for a free place, brings the bytes in, and gives them their
    /// name.
    ///
    /// `declared` is the type the sender said it has.
    pub async fn upload<E>(
        self: &Arc<Self>,
        upload: Upload<'_>,
        declared: &str,
        body: impl Stream<Item = Result<Bytes, E>> + Unpin,
    ) -> Result<Object> {
        let busy =
            || Error::unavailable("Too many files are being uploaded. Try again in a moment.");
        let _permit = tokio::time::timeout(Duration::from_secs(10), self.uploads.acquire())
            .await
            .map_err(|_| busy())?
            .map_err(|_| busy())?;
        let mut arriving = self.arriving(LONGEST_UPLOAD).await?;
        let done = tokio::time::timeout(
            LONGEST_UPLOAD - Duration::from_secs(600),
            self.bring(&upload, &arriving, declared, body),
        )
        .await
        .unwrap_or_else(|_| Err(upload_stopped()));
        let arrived = done.inspect_err(|_| {
            self.refused.fetch_add(1, Ordering::Relaxed);
        })?;
        self.settle(&upload, &mut arriving, &arrived).await
    }

    /// Writes the bytes to a file beside the store while counting and hashing them, looks at
    /// what they are, and hands them to the store.
    async fn bring<E>(
        &self,
        upload: &Upload<'_>,
        arriving: &Arriving,
        declared: &str,
        mut body: impl Stream<Item = Result<Bytes, E>> + Unpin,
    ) -> Result<Arrived> {
        let mut file = tokio::fs::File::create(&arriving.file)
            .await
            .map_err(Error::internal)?;
        let (mut hash, mut size, mut head) =
            (Sha256::new(), 0u64, Vec::with_capacity(sniff::HEAD_BYTES));
        while let Some(part) = tokio::time::timeout(self.limits.idle, body.next())
            .await
            .map_err(|_| upload_stopped())?
        {
            let part = part.map_err(|_| upload_stopped())?;
            size += part.len() as u64;
            upload.fits(size)?;
            if head.len() < sniff::HEAD_BYTES {
                head.extend_from_slice(&part[..part.len().min(sniff::HEAD_BYTES - head.len())]);
            }
            hash.update(&part);
            file.write_all(&part).await.map_err(Error::internal)?;
        }
        file.flush().await.map_err(Error::internal)?;
        drop(file);
        let content_type = sniff::settle_type(declared, &head);
        upload.bucket.accepts(&content_type, size as i64)?;
        upload.typed(&content_type)?;
        let sha256 = hex::encode(hash.finalize());
        let arrived = Arrived {
            blob: arriving.blob.clone(),
            size: size as i64,
            content_type,
            etag: sha256[..32].to_owned(),
        };
        // before the bytes travel on, and again when they are given their name
        upload.check(self, Some(&arrived)).await?;
        self.store
            .put(&arriving.blob, &arriving.file, size, &sha256)
            .await?;
        Ok(arrived)
    }

    /// The file is there from here on, all of it, or it never was.
    pub async fn settle(
        &self,
        upload: &Upload<'_>,
        arriving: &mut Arriving,
        arrived: &Arrived,
    ) -> Result<Object> {
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        self.lock(&tx, &mut [(&upload.bucket.name, upload.key)])
            .await?;
        let old = self
            .find(&tx, &upload.bucket.name, upload.key, "FOR UPDATE")
            .await?;
        let new = upload.object(Some(arrived), old.as_ref());
        upload.decide(&new, old.as_ref())?;
        if tx
            .execute(
                "DELETE FROM files.loose WHERE blob = $1 AND arriving",
                &[&arrived.blob],
            )
            .await?
            == 0
        {
            return Err(upload_stopped());
        }
        let placed = self.place(&tx, &new, old.as_ref(), &upload.by).await?;
        tx.commit().await?;
        arriving.placed = true;
        self.app.events.wake();
        Ok(placed)
    }
}

/// The answer to an upload that ended early. The client may try again.
fn upload_stopped() -> Error {
    Error::new(
        StatusCode::REQUEST_TIMEOUT,
        "upload_stopped",
        "The upload stopped before all of the file was here.",
    )
}
