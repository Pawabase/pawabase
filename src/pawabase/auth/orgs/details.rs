//! An organization itself.

use ax1s_db::{Executor, Record, Sql};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

use crate::engine::{Error, Result};

/// One organization.
#[derive(Clone, Debug)]
pub struct Details {
    pub id: i64,
    pub slug: String,
    pub name: String,
    pub metadata: Value,
    pub app_metadata: Value,
    pub require_mfa: bool,
    pub max_members: Option<i32>,
    pub suspended_at: Option<DateTime<Utc>>,
    pub created_at: DateTime<Utc>,
}

impl Details {
    /// From a row that starts with [`COLUMNS`].
    pub fn read(row: &Record) -> Self {
        Self {
            id: row.get(0),
            slug: row.get(1),
            name: row.get(2),
            metadata: row.get(3),
            app_metadata: row.get(4),
            require_mfa: row.get(5),
            max_members: row.get(6),
            suspended_at: row.get(7),
            created_at: row.get(8),
        }
    }

    /// As apps see it.
    pub fn view(&self) -> Value {
        json!({
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "metadata": self.metadata,
            "app_metadata": self.app_metadata,
            "require_mfa": self.require_mfa,
            "max_members": self.max_members,
            "suspended": self.suspended_at.is_some(),
            "created_at": self.created_at,
        })
    }
}

/// What [`Details::read`] needs, from `auth.orgs o`. More columns may follow: they start at 9.
pub const COLUMNS: &str = "o.id, o.slug, o.name, o.metadata, o.app_metadata, o.require_mfa, \
    o.max_members, o.suspended_at, o.created_at";

/// One by its id.
pub async fn details(db: &dyn Executor, id: i64) -> Result<Details> {
    db.maybe::<Record>(Sql::numbered(
        format!("SELECT {COLUMNS} FROM auth.orgs o WHERE o.id = $1"),
        &[&id],
    ))
    .await?
    .as_ref()
    .map(Details::read)
    .ok_or_else(|| Error::not_found("There is no such organization."))
}
