//! A bucket as it is stored in `files.buckets`, and what it accepts.

use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use kernel::{Error, Result, policy::Cond};
use serde_json::{Value, json};
use tokio_postgres::Row;

use crate::buckets::pictures::PictureLimits;

/// The largest file when a bucket sets no size: 50 MB.
pub const DEFAULT_MAX_SIZE: i64 = 50 << 20;

/// The largest size a bucket can set: 5 GB. S3 takes no larger file in one piece.
pub const LARGEST_MAX_SIZE: i64 = 5 << 30;

/// What [`Bucket::from`] reads, in this order. New columns go at the end.
pub const COLUMNS: &str = r#"name, public, "read", "write", "delete", list, max_size, types, cache_seconds, description, created_at, updated_at, "update", pictures"#;

/// What someone wants to do with a file. The numbers are places in [`Bucket::policies`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Read,
    Write,
    Delete,
    List,
    Update,
}

/// A bucket: its policies as they were written and as they are evaluated, and what it accepts.
pub struct Bucket {
    pub name: String,
    pub public: bool,
    pub policies: [Option<Value>; 5],
    conds: [Option<Cond>; 5],
    pub max_size: Option<i64>,
    pub types: Vec<String>,
    pub cache_seconds: i32,
    pub description: String,
    pub pictures: PictureLimits,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
}

impl Bucket {
    /// Reads a row of [`COLUMNS`].
    ///
    /// A policy that cannot be read allows nothing. That can only happen when the database was
    /// changed by hand, and then closed is the safe way to be wrong.
    pub fn from(row: &Row) -> Self {
        let name: String = row.get(0);
        let policies: [Option<Value>; 5] =
            [row.get(2), row.get(3), row.get(4), row.get(5), row.get(12)];
        // one that cannot be read allows nothing
        let conds = policies.each_ref().map(|p| {
            p.as_ref().map(|p| {
                Cond::read(p).unwrap_or_else(|error| {
                    tracing::error!(bucket = name, %error, "a bucket's policy cannot be read");
                    Cond::Const(false)
                })
            })
        });
        Self {
            name,
            public: row.get(1),
            policies,
            conds,
            max_size: row.get(6),
            types: row.get(7),
            cache_seconds: row.get(8),
            description: row.get(9),
            pictures: serde_json::from_value(row.get(13)).unwrap_or_default(),
            created_at: row.get(10),
            updated_at: row.get(11),
        }
    }

    /// The largest file it takes, in bytes.
    pub fn most(&self) -> i64 {
        self.max_size
            .unwrap_or(DEFAULT_MAX_SIZE)
            .min(LARGEST_MAX_SIZE)
    }

    /// Whether it takes files of a type: all, or those it names (`image/png`, `image/*`).
    pub fn takes(&self, content_type: &str) -> bool {
        let plain = content_type
            .split(';')
            .next()
            .unwrap_or_default()
            .trim()
            .to_ascii_lowercase();
        self.types.is_empty()
            || self.types.iter().any(|t| {
                t == "*/*"
                    || *t == plain
                    || t.strip_suffix('*')
                        .is_some_and(|start| start.ends_with('/') && plain.starts_with(start))
            })
    }

    /// The policy for an action. Delete and update fall back to `write`, list to `read`, so that
    /// a bucket needs two policies and not five.
    pub fn cond(&self, action: Action) -> Option<&Cond> {
        let own = self.conds[action as usize].as_ref();
        match action {
            Action::Delete | Action::Update => own.or(self.conds[Action::Write as usize].as_ref()),
            Action::List => own.or(self.conds[Action::Read as usize].as_ref()),
            _ => own,
        }
    }

    /// Everything about it, for Studio.
    pub fn manage(&self) -> Value {
        let [read, write, delete, list, update] = &self.policies;
        json!({
            "name": self.name,
            "public": self.public,
            "policies": {
                "read": read,
                "write": write,
                "delete": delete,
                "list": list,
                "update": update,
            },
            "pictures": self.pictures,
            "max_size": self.max_size,
            "types": self.types,
            "cache_seconds": self.cache_seconds,
            "description": self.description,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        })
    }

    /// What the client's `listBuckets` shows.
    pub fn shown(&self) -> Value {
        json!({
            "name": self.name,
            "public": self.public,
            "accepts": self.types,
            "max_bytes": self.most(),
        })
    }
}

impl Bucket {
    /// Refuses a file that is too large or of a type the bucket does not take.
    pub fn accepts(&self, content_type: &str, size: i64) -> Result<()> {
        if size > self.most() {
            return Err(too_large(self.most()));
        }
        if !self.takes(content_type) {
            return Err(Error::new(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                "type_not_accepted",
                format!("This bucket does not take files of the type {content_type}."),
            )
            .details(json!({"accepts": self.types})));
        }
        Ok(())
    }
}

/// The refusal of a file that is too large, with the most that is allowed for the client to
/// show.
pub(crate) fn too_large(most: i64) -> Error {
    Error::new(
        StatusCode::PAYLOAD_TOO_LARGE,
        "file_too_large",
        format!("The file is larger than the {most} bytes allowed here."),
    )
    .details(json!({"max_bytes": most}))
}
