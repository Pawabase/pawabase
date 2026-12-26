//! A file on its way in. It is written beside the others first, and has its name only once all of it is safe.
//!
//! Its blob is written down as loose before a byte is stored. Whatever then goes wrong (a refusal, someone who leaves, a crash), the sweeper finds it there.

use std::{path::PathBuf, sync::{Arc, atomic::Ordering}, time::Duration};
use axum::http::StatusCode;
use bytes::Bytes;
use futures::{Stream, StreamExt};
use kernel::{Error, Result};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;
use crate::{Files, bucket::Bucket, object::{By, Object}, sniff};

type Allowed<'a> = Box<dyn Fn(&Object, Option<&Object>) -> bool + Send + Sync + 'a>;
pub struct Upload<'a> {
    pub bucket: &'a Bucket, pub key: &'a str, pub most: i64, /// The one type it may be, when a link says so.
    pub only: Option<String>, pub only_new: bool,
    pub metadata: Option<Value>, pub owner: Option<String>, pub by: By, /// Whether the new file may be there, in place of the old one if there is one.
    pub allowed: Allowed<'a>,
}
/// The bytes, once they are in the store.
pub struct Arrived { pub blob: String, pub size: i64, pub content_type: String, pub etag: String }

impl Bucket {
    pub fn accepts(&self, content_type: &str, size: i64) -> Result<()> {
        if size > self.most() { return Err(too_large(self.most())); }
        if !self.takes(content_type) { return Err(Error::new(StatusCode::UNSUPPORTED_MEDIA_TYPE, "type_not_accepted", format!("This bucket does not take files of the type {content_type}.")).details(json!({"accepts": self.types}))); }
        Ok(())
    }
}
fn too_large(most: i64) -> Error { Error::new(StatusCode::PAYLOAD_TOO_LARGE, "file_too_large", format!("The file is larger than the {most} bytes allowed here.")).details(json!({"max_bytes": most})) }

impl Upload<'_> {
    pub fn fits(&self, size: u64) -> Result<()> { if size > self.most as u64 { Err(too_large(self.most)) } else { Ok(()) } }
    fn decide(&self, new: &Object, old: Option<&Object>) -> Result<()> {
        if !(self.allowed)(new, old) { return Err(Error::forbidden("The bucket's policy does not allow this.")); }
        if old.is_some() && self.only_new { return Err(Error::new(StatusCode::PRECONDITION_FAILED, "already_exists", "There is a file with that name already.")); }
        Ok(())
    }
    fn object(&self, arrived: Option<&Arrived>, old: Option<&Object>) -> Object {
        // who replaces a file does not become its owner
        let owner_id = old.map_or(self.owner.clone(), |o| o.owner_id.clone());
        let (blob, size, content_type, etag) = arrived.map_or(Default::default(), |a| (a.blob.clone(), a.size, a.content_type.clone(), a.etag.clone()));
        let now = chrono::Utc::now();
        Object { bucket: self.bucket.name.clone(), name: self.key.into(), blob, owner_id, size, content_type, etag, metadata: self.metadata.clone().or_else(|| old.map(|o| o.metadata.clone())).unwrap_or_else(|| json!({})), created_at: old.map_or(now, |o| o.created_at), updated_at: now }
    }
    /// Whether it would be allowed as things are now.
    pub async fn check(&self, files: &Files, arrived: Option<&Arrived>) -> Result<()> {
        let old = files.find(&files.app.db().await?, &self.bucket.name, self.key, "").await?;
        self.decide(&self.object(arrived, old.as_ref()), old.as_ref())
    }
}

/// Lets go of what arrived unless it found its place.
pub struct Arriving { files: Arc<Files>, pub blob: String, file: PathBuf, placed: bool }
impl Arriving { /// Someone else writes it, and has until it is due.
    pub fn leave(&mut self) { self.placed = true; } }
impl Drop for Arriving {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.file);
        if self.placed { return; }
        let (files, blob) = (self.files.clone(), std::mem::take(&mut self.blob));
        tokio::spawn(async move {
            // if it was placed after all there is no such row any more
            match files.app.db().await { Ok(client) => { let _ = client.execute("UPDATE files.loose SET arriving = false, due = now() WHERE blob = $1", &[&blob]).await; } Err(_) => return }
            files.sweep.notify_one();
        });
    }
}
/// Nothing takes longer than this to arrive.
const LONGEST: Duration = Duration::from_secs(86_400);

impl Files {
    pub async fn arriving(self: &Arc<Self>, lasts: Duration) -> Result<Arriving> {
        let blob = kernel::id();
        self.app.db().await?.execute("INSERT INTO files.loose (blob, arriving, due) VALUES ($1, true, now() + make_interval(secs => $2))", &[&blob, &lasts.as_secs_f64()]).await?;
        Ok(Arriving { files: self.clone(), file: self.tmp.join(&blob), blob, placed: false })
    }
    pub async fn upload<E>(self: &Arc<Self>, upload: Upload<'_>, declared: &str, body: impl Stream<Item = Result<Bytes, E>> + Unpin) -> Result<Object> {
        let busy = || Error::unavailable("Too many files are being uploaded. Try again in a moment.");
        let _permit = tokio::time::timeout(Duration::from_secs(10), self.uploads.acquire()).await.map_err(|_| busy())?.map_err(|_| busy())?;
        let mut arriving = self.arriving(LONGEST).await?;
        let done = tokio::time::timeout(LONGEST - Duration::from_secs(600), self.bring(&upload, &arriving, declared, body)).await.unwrap_or_else(|_| Err(stopped()));
        let arrived = done.inspect_err(|_| { self.refused.fetch_add(1, Ordering::Relaxed); })?;
        self.settle(&upload, &mut arriving, &arrived).await
    }
    async fn bring<E>(&self, upload: &Upload<'_>, arriving: &Arriving, declared: &str, mut body: impl Stream<Item = Result<Bytes, E>> + Unpin) -> Result<Arrived> {
        let mut file = tokio::fs::File::create(&arriving.file).await.map_err(Error::internal)?;
        let (mut hash, mut size, mut head) = (Sha256::new(), 0u64, Vec::with_capacity(sniff::HEAD));
        while let Some(part) = tokio::time::timeout(self.limits.idle, body.next()).await.map_err(|_| stopped())? {
            let part = part.map_err(|_| stopped())?;
            size += part.len() as u64;
            upload.fits(size)?;
            if head.len() < sniff::HEAD { head.extend_from_slice(&part[..part.len().min(sniff::HEAD - head.len())]); }
            hash.update(&part);
            file.write_all(&part).await.map_err(Error::internal)?;
        }
        file.flush().await.map_err(Error::internal)?;
        drop(file);
        let content_type = sniff::settle(declared, &head);
        upload.bucket.accepts(&content_type, size as i64)?;
        upload.typed(&content_type)?;
        let sha256 = hex::encode(hash.finalize());
        let arrived = Arrived { blob: arriving.blob.clone(), size: size as i64, content_type, etag: sha256[..32].to_owned() };
        // before the bytes travel on, and again when they are given their name
        upload.check(self, Some(&arrived)).await?;
        self.store.put(&arriving.blob, &arriving.file, size, &sha256).await?;
        Ok(arrived)
    }
    /// The file is there from here on, all of it, or it never was.
    pub async fn settle(&self, upload: &Upload<'_>, arriving: &mut Arriving, arrived: &Arrived) -> Result<Object> {
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        self.lock(&tx, &mut [(&upload.bucket.name, upload.key)]).await?;
        let old = self.find(&tx, &upload.bucket.name, upload.key, "FOR UPDATE").await?;
        let new = upload.object(Some(arrived), old.as_ref());
        upload.decide(&new, old.as_ref())?;
        if tx.execute("DELETE FROM files.loose WHERE blob = $1 AND arriving", &[&arrived.blob]).await? == 0 { return Err(stopped()); }
        let placed = self.place(&tx, &new, old.as_ref(), &upload.by).await?;
        tx.commit().await?;
        arriving.placed = true;
        self.app.events.wake();
        Ok(placed)
    }
}
impl Upload<'_> {
    pub fn typed(&self, content_type: &str) -> Result<()> {
        let plain = |t: &str| t.split(';').next().unwrap_or_default().trim().to_ascii_lowercase();
        match &self.only { Some(only) if plain(only) != plain(content_type) => Err(Error::new(StatusCode::UNSUPPORTED_MEDIA_TYPE, "type_not_accepted", format!("This link takes a file of the type {only}."))), _ => Ok(()) }
    }
}
fn stopped() -> Error { Error::new(StatusCode::REQUEST_TIMEOUT, "upload_stopped", "The upload stopped before all of the file was here.") }
