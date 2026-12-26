//! A file as it is stored in `files.objects`.

use chrono::{DateTime, Utc};
use kernel::{Ctx, Error};
use serde_json::{Value, json};
use tokio_postgres::Row;

use crate::state::Files;

/// What [`Object::from`] reads from `files.objects o`, in this order.
pub const COLUMNS: &str = "o.bucket, o.name, o.blob, o.owner_id, o.size, o.content_type, \
    o.etag, o.metadata, o.created_at, o.updated_at";

/// A file: everything but its bytes, which are the blob named here.
#[derive(Clone, Debug)]
pub struct Object {
    pub bucket: String,
    pub name: String,
    pub blob: String,
    pub owner_id: Option<String>,
    pub size: i64,
    pub content_type: String,
    pub etag: String,
    pub metadata: Value,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
}

impl Object {
    /// Reads a row of [`COLUMNS`].
    pub fn from(row: &Row) -> Self {
        Self {
            bucket: row.get(0),
            name: row.get(1),
            blob: row.get(2),
            owner_id: row.get(3),
            size: row.get(4),
            content_type: row.get(5),
            etag: row.get(6),
            metadata: row.get(7),
            created_at: row.get(8),
            updated_at: row.get(9),
        }
    }

    /// What policies see as `$record`. `folder` is the first part of the name, so that "everyone
    /// has a folder of their own" is easy to write.
    pub fn record(&self) -> Value {
        let folder = self.name.split_once('/').map_or("", |(first, _)| first);
        json!({
            "name": self.name,
            "bucket": self.bucket,
            "folder": folder,
            "owner_id": self.owner_id,
            "size": self.size,
            "content_type": self.content_type,
            "metadata": self.metadata,
            "created_at": self.created_at,
        })
    }

    /// What functions and webhooks are told about it.
    pub(crate) fn event(&self) -> Value {
        json!({
            "bucket": self.bucket,
            "key": self.name,
            "size": self.size,
            "content_type": self.content_type,
            "etag": self.etag,
            "owner_id": self.owner_id,
        })
    }

    /// What the sender is told once it is stored.
    pub fn stored(&self, files: &Files) -> Value {
        json!({
            "bucket": self.bucket,
            "key": self.name,
            "size": self.size,
            "content_type": self.content_type,
            "etag": self.etag,
            "url": files.url(&self.bucket, &self.name),
        })
    }
}

/// On whose behalf a file changes, once that was allowed.
pub struct ChangedBy {
    pub actor: Option<String>,
    pub depth: i32,
}

impl ChangedBy {
    /// Takes it from the request.
    pub fn of(ctx: &Ctx) -> Self {
        Self {
            actor: ctx.actor().map(Into::into),
            depth: ctx.depth,
        }
    }
}

/// The answer for a file that is not there, and for one the caller may not know of. They must
/// not differ.
pub fn file_not_found() -> Error {
    Error::not_found("There is no such file.")
}
