//! Making keys, showing them, and taking them back.

use ax1s_db::{Executor, Record, Sql, sql};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use super::scopes::permissions;
use crate::auth::service::{Svc, unprocessable};
use crate::engine::{
    Error, Result,
    access::{MACHINE, PERSON},
    crypto::{sha256, word},
};

/// How the session of a person's key starts, in place of a real one.
pub const KEY_SESSION: &str = "key:";
/// How much of a key is shown, to tell it from others.
const SHOWN: usize = 12;

/// A key to be made.
#[derive(Deserialize)]
pub struct New {
    #[serde(default)]
    pub name: String,
    /// Limits it to these permissions.
    #[serde(default)]
    pub scopes: Vec<String>,
    pub expires_in_days: Option<i64>,
    /// The organization a person's key works in.
    pub org: Option<String>,
}

/// Whom a key is for.
#[derive(Clone, Copy)]
pub enum Owner<'a> {
    Person(&'a str),
    Machine(&'a str),
}

/// How many keys one owner may have, and how many days one may live at most (0: for ever).
pub struct Limits {
    pub keys: i64,
    pub days: i64,
}

impl New {
    /// How many days it lives, or nothing for ever.
    fn days(&self, longest: i64) -> Result<Option<i32>> {
        let days = match self.expires_in_days {
            None if longest == 0 => return Ok(None),
            None => longest,
            Some(days) if days < 1 => {
                return Err(unprocessable("expires_in_days is 1 or more."));
            }
            Some(days) if longest > 0 && days > longest => {
                return Err(unprocessable(format!("A key may live at most {longest} days.")));
            }
            Some(days) => days,
        };
        Ok(Some(days.min(3650) as i32))
    }

    /// Makes it, and gives back how it is shown from now on, with the key itself for the only
    /// time.
    pub async fn make(
        &self,
        db: &dyn Executor,
        owner: Owner<'_>,
        org: Option<i64>,
        limits: Limits,
    ) -> Result<Value> {
        let name = self.name.trim();
        if name.chars().count() > 120 {
            return Err(unprocessable("A key's name has at most 120 characters."));
        }
        let (days, scopes) = (self.days(limits.days)?, permissions(&self.scopes)?);
        let (start, person, machine) = match owner {
            Owner::Person(id) => (PERSON, Some(id), None),
            Owner::Machine(id) => (MACHINE, None, Some(id)),
        };
        let key = format!("{start}{}", word(30));
        let shown: String = key.chars().take(SHOWN).collect();
        let id = crate::engine::id();
        // counted in the same statement: two at once do not both get the last place
        let made = db
            .run(sql!(
                "INSERT INTO auth.keys (id, user_id, machine_id, name, hash, shown, scopes, \
                    org_id, expires_at) SELECT {id}, {person}, {machine}, {name}, {sha256(&key)}, \
                    {shown}, {scopes}, {org}::bigint, now() + make_interval(days => {days}::int) \
                    WHERE (SELECT count(*) FROM auth.keys WHERE revoked_at IS NULL \
                    AND (expires_at IS NULL OR expires_at > now()) \
                    AND (user_id = {person} OR machine_id = {machine})) < {limits.keys}"
            ))
            .await?;
        if made == 0 {
            return Err(Error::conflict(format!(
                "There can be at most {} keys. Take one back first.",
                limits.keys
            ))
            .code("too_many_keys"));
        }
        let mut view = list(db, "k.id = $1", &id, 1).await?.pop().unwrap_or_default();
        view["key"] = json!(key);
        Ok(view)
    }
}

/// The keys a condition holds for, newest first. `which` is SQL of ours over `k`, with one value.
pub async fn list(db: &dyn Executor, which: &str, value: &str, most: i64) -> Result<Vec<Value>> {
    Ok(db
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT k.id, k.name, k.shown, k.scopes, o.slug, k.created_at, k.expires_at, \
                    k.last_used_at, k.last_ip, CASE WHEN k.revoked_at IS NOT NULL THEN 'revoked' \
                    WHEN k.expires_at <= now() THEN 'expired' ELSE 'active' END, k.user_id, \
                    u.email, k.machine_id FROM auth.keys k \
                    LEFT JOIN auth.orgs o ON o.id = k.org_id \
                    LEFT JOIN auth.users u ON u.id = k.user_id \
                    WHERE {which} ORDER BY k.created_at DESC, k.id DESC LIMIT $2"
            ),
            &[&value, &most],
        ))
        .await?
        .iter()
        .map(|row| {
            let mut view = json!({
                "id": row.get::<_, String>(0),
                "name": row.get::<_, String>(1),
                "prefix": row.get::<_, String>(2),
                "scopes": row.get::<_, Vec<String>>(3),
                "org": row.get::<_, Option<String>>(4),
                "created_at": row.get::<_, DateTime<Utc>>(5),
                "expires_at": row.get::<_, Option<DateTime<Utc>>>(6),
                "last_used_at": row.get::<_, Option<DateTime<Utc>>>(7),
                "last_ip": row.get::<_, Option<String>>(8),
                "status": row.get::<_, String>(9),
            });
            if let Some(user) = row.get::<_, Option<String>>(10) {
                view["user_id"] = json!(user);
                view["user_email"] = json!(row.get::<_, Option<String>>(11));
            } else {
                view["machine_id"] = json!(row.get::<_, Option<String>>(12));
            }
            view
        })
        .collect())
}

/// Takes a key back, when `whose` allows it: SQL of ours over `auth.keys`, with one value.
pub async fn revoke(db: &dyn Executor, id: &str, whose: &str, value: &str) -> Result<()> {
    let done = db
        .run(Sql::numbered(
            format!(
                "UPDATE auth.keys SET revoked_at = now() \
                    WHERE id = $1 AND revoked_at IS NULL AND {whose}"
            ),
            &[&id, &value],
        ))
        .await?;
    if done == 0 { Err(Error::not_found("There is no such key.")) } else { Ok(()) }
}

impl Svc {
    /// Keys, or whoever they stand for, have changed: no server goes on with what it remembers.
    pub async fn keys_changed(&self) -> Result<()> {
        self.known.forget();
        self.app.tell(super::resolve::CHANGED).await
    }
}
