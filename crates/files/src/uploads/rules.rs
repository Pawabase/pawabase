//! What an upload is, and whether it may end up where it is meant to go.

use axum::http::StatusCode;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::{
    buckets::model::{Bucket, too_large},
    objects::model::{ChangedBy, Object},
    state::Files,
};

/// Asks whether a file may be placed over the one that is there now, if there is one.
type AllowedCheck<'a> = Box<dyn Fn(&Object, Option<&Object>) -> bool + Send + Sync + 'a>;

/// One upload: where it goes and what it may be. A request with a key and a signed link both end
/// up as this.
pub struct Upload<'a> {
    pub bucket: &'a Bucket,
    pub key: &'a str,
    pub most: i64,
    /// The one type it may be, when a link says so.
    pub only: Option<String>,
    pub only_new: bool,
    pub metadata: Option<Value>,
    pub owner: Option<String>,
    pub by: ChangedBy,
    /// Whether the new file may be there, in place of the old one if there is one.
    pub allowed: AllowedCheck<'a>,
}

/// The bytes, once they are in the store.
pub struct Arrived {
    pub blob: String,
    pub size: i64,
    pub content_type: String,
    pub etag: String,
}

impl Upload<'_> {
    /// Refuses more bytes than are allowed. Asked again and again while they come in.
    pub fn fits(&self, size: u64) -> Result<()> {
        if size > self.most as u64 {
            Err(too_large(self.most))
        } else {
            Ok(())
        }
    }

    /// Asks the policy, and whether a file may be replaced at all.
    pub(crate) fn decide(&self, new: &Object, old: Option<&Object>) -> Result<()> {
        if !(self.allowed)(new, old) {
            return Err(Error::forbidden("The bucket's policy does not allow this."));
        }
        if old.is_some() && self.only_new {
            return Err(Error::new(
                StatusCode::PRECONDITION_FAILED,
                "already_exists",
                "There is a file with that name already.",
            ));
        }
        Ok(())
    }

    /// The file as it would be: from what arrived if anything did, and from the one it replaces.
    pub(crate) fn object(&self, arrived: Option<&Arrived>, old: Option<&Object>) -> Object {
        // who replaces a file does not become its owner
        let owner_id = old.map_or(self.owner.clone(), |o| o.owner_id.clone());
        let (blob, size, content_type, etag) = arrived.map_or(Default::default(), |a| {
            (
                a.blob.clone(),
                a.size,
                a.content_type.clone(),
                a.etag.clone(),
            )
        });
        let now = chrono::Utc::now();
        Object {
            bucket: self.bucket.name.clone(),
            name: self.key.into(),
            blob,
            owner_id,
            size,
            content_type,
            etag,
            metadata: self
                .metadata
                .clone()
                .or_else(|| old.map(|o| o.metadata.clone()))
                .unwrap_or_else(|| json!({})),
            created_at: old.map_or(now, |o| o.created_at),
            updated_at: now,
        }
    }

    /// Whether it would be allowed as things are now. Asked before the bytes are taken, so that
    /// nobody sends a gigabyte to be refused.
    pub async fn check(&self, files: &Files, arrived: Option<&Arrived>) -> Result<()> {
        let old = files
            .find(&files.app.db().await?, &self.bucket.name, self.key, "")
            .await?;
        self.decide(&self.object(arrived, old.as_ref()), old.as_ref())
    }
}

impl Upload<'_> {
    /// Refuses another type than the one a link was made for.
    pub fn typed(&self, content_type: &str) -> Result<()> {
        let plain = |t: &str| {
            t.split(';')
                .next()
                .unwrap_or_default()
                .trim()
                .to_ascii_lowercase()
        };
        match &self.only {
            Some(only) if plain(only) != plain(content_type) => Err(Error::new(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                "type_not_accepted",
                format!("This link takes a file of the type {only}."),
            )),
            _ => Ok(()),
        }
    }
}
