//! Email domains an organization says are its own, and the record in DNS that proves it.
//!
//! Whoever has a confirmed address at a proved domain can join, and the organization's own sign-in
//! is for those people. Any number may name a domain, but only one can prove it.

use ax1s_db::{Executor, Record, Sql, sql};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use super::roles::{OWNER, Role, role};
use crate::auth::service::{Svc, unprocessable};
use crate::engine::{Error, Result, crypto::word};

/// Where the record goes, and what stands before the word in it.
const RECORD: &str = "_pawabase-verification";
const PROOF: &str = "pawabase-verification=";
const MOST: i64 = 50;
/// Anyone can have an address here, so nobody can own them.
const EVERYBODYS: [&str; 24] = [
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "yahoo.com",
    "ymail.com",
    "icloud.com",
    "me.com",
    "mac.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "gmx.com",
    "gmx.de",
    "mail.com",
    "yandex.com",
    "yandex.ru",
    "zoho.com",
    "qq.com",
    "163.com",
    "fastmail.com",
    "hey.com",
];
const COLUMNS: &str = "id, domain, token, who_joins, role, verified_at";

/// One domain of an organization.
pub struct Domain {
    id: i64,
    pub domain: String,
    token: String,
    who_joins: String,
    role: String,
    verified_at: Option<DateTime<Utc>>,
}

/// What can be said about one.
#[derive(Deserialize)]
pub struct Said {
    /// `off`: nobody joins by themselves; `suggest`: people see the organization and can join;
    /// `join`: they are members as soon as they sign in.
    pub join: Option<String>,
    pub role: Option<String>,
    /// Only an admin of the project may say this without a record.
    pub verified: Option<bool>,
}

impl Said {
    /// The role they name, when one is and it can be given this way.
    pub fn check<'a>(&self, roles: &'a [Role]) -> Result<Option<&'a Role>> {
        if self.join.as_deref().is_some_and(|join| !matches!(join, "off" | "suggest" | "join")) {
            return Err(unprocessable("join is off, suggest or join."));
        }
        if self.role.as_deref() == Some(OWNER) {
            return Err(unprocessable("People who join through a domain cannot be owners."));
        }
        self.role.as_deref().map(|key| role(roles, key)).transpose()
    }
}

impl Domain {
    fn read(row: &Record) -> Self {
        Self {
            id: row.get(0),
            domain: row.get(1),
            token: row.get(2),
            who_joins: row.get(3),
            role: row.get(4),
            verified_at: row.get(5),
        }
    }

    pub fn view(&self) -> Value {
        json!({
            "id": self.id,
            "domain": self.domain,
            "verified": self.verified_at.is_some(),
            "verified_at": self.verified_at,
            "join": self.who_joins,
            "role": self.role,
            "dns_record": self.verified_at.is_none().then(|| self.record()),
        })
    }

    fn record(&self) -> Value {
        json!({
            "type": "TXT",
            "name": format!("{RECORD}.{}", self.domain),
            "value": format!("{PROOF}{}", self.token),
        })
    }

    /// An organization's domains.
    pub async fn all(db: &dyn Executor, org: i64) -> Result<Vec<Self>> {
        let sql = format!("SELECT {COLUMNS} FROM auth.org_domains WHERE org_id = $1 ORDER BY 2");
        Ok(db.all::<Record>(Sql::numbered(sql, &[&org])).await?.iter().map(Self::read).collect())
    }

    pub async fn find(db: &dyn Executor, org: i64, domain: &str) -> Result<Self> {
        let sql =
            format!("SELECT {COLUMNS} FROM auth.org_domains WHERE org_id = $1 AND domain = $2");
        db.maybe::<Record>(Sql::numbered(sql, &[&org, &domain.trim().to_lowercase()]))
            .await?
            .as_ref()
            .map(Self::read)
            .ok_or_else(|| Error::not_found("There is no such domain."))
    }

    /// Writes down that an organization says a domain is its own.
    pub async fn add(db: &dyn Executor, org: i64, domain: &str, said: &Said) -> Result<Self> {
        let domain = clean(domain)?;
        let there: i64 =
            db.value(sql!("SELECT count(*) FROM auth.org_domains WHERE org_id = {org}")).await?;
        if there >= MOST {
            return Err(Error::conflict(format!("An organization has at most {MOST} domains."))
                .code("domain_limit"));
        }
        let made = db
            .run(sql!(
                "INSERT INTO auth.org_domains (org_id, domain, token, who_joins, role) \
                    VALUES ({org}, {domain}, {word(24)}, \
                    coalesce({said.join}, 'suggest'), coalesce({said.role}, 'member')) \
                    ON CONFLICT (org_id, domain) DO NOTHING"
            ))
            .await?;
        if made == 0 {
            return Err(
                Error::conflict("This organization has that domain already.").code("domain_exists")
            );
        }
        if said.verified == Some(true) {
            Self::find(db, org, &domain).await?.proved(db).await?;
        }
        Self::find(db, org, &domain).await
    }

    /// Changes who joins and as what, and for an admin whether it is proved.
    pub async fn change(&self, db: &dyn Executor, org: i64, said: &Said) -> Result<Self> {
        db.run(sql!(
            "UPDATE auth.org_domains SET who_joins = coalesce({said.join}, who_joins), \
                role = coalesce({said.role}, role) WHERE id = {self.id}"
        ))
        .await?;
        match said.verified {
            Some(true) => self.proved(db).await?,
            Some(false) => {
                db.run(sql!("UPDATE auth.org_domains SET verified_at = NULL WHERE id = {self.id}"))
                    .await?;
            }
            None => {}
        }
        Self::find(db, org, &self.domain).await
    }

    async fn proved(&self, db: &dyn Executor) -> Result<()> {
        // two at the same moment: the index lets one through
        let done = db
            .run(sql!(
                "UPDATE auth.org_domains SET verified_at = coalesce(verified_at, now()) \
                    WHERE id = {self.id} AND NOT EXISTS (SELECT 1 FROM auth.org_domains o \
                    WHERE o.domain = {self.domain} AND o.verified_at IS NOT NULL \
                    AND o.id <> {self.id})"
            ))
            .await?;
        if done == 0 {
            return Err(Error::conflict("Another organization has proved that domain is its own.")
                .code("domain_taken"));
        }
        Ok(())
    }

    /// Looks for the record. Says whether it was only proved now.
    pub async fn prove(&self, svc: &Svc) -> Result<bool> {
        if self.verified_at.is_some() {
            return Ok(false);
        }
        let dns = svc.dns().map_err(Error::internal)?;
        let (name, proof) = (format!("{RECORD}.{}", self.domain), format!("{PROOF}{}", self.token));
        let there = dns.has_txt(&name, &proof).await.unwrap_or_else(|error| {
            tracing::warn!(%error, name, "a domain's record could not be looked up");
            false
        });
        if !there {
            return Err(unprocessable(
                "The TXT record is not there yet. A change in DNS can take a while.",
            )
            .code("dns_record_missing")
            .details(json!({"dns_record": self.record()})));
        }
        self.proved(&svc.app.db).await?;
        Ok(true)
    }

    pub async fn remove(&self, db: &dyn Executor) -> Result<()> {
        db.run(sql!("DELETE FROM auth.org_domains WHERE id = {self.id}")).await?;
        Ok(())
    }
}

/// The domain of an address.
pub fn domain_of(email: &str) -> Option<String> {
    email.rsplit_once('@').map(|(_, domain)| domain.trim().to_lowercase())
}

/// A domain as addresses have it: small letters, and other scripts as DNS writes them.
fn clean(domain: &str) -> Result<String> {
    let wrong = || unprocessable("That is not a domain, like example.com.");
    let given = domain.trim().trim_start_matches('@').trim_end_matches('.');
    let Ok(url::Host::Domain(domain)) = url::Host::parse(given) else {
        return Err(wrong());
    };
    let label = |label: &str| {
        !label.is_empty()
            && label.len() <= 63
            && !label.starts_with('-')
            && !label.ends_with('-')
            && label.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
    };
    if !domain.contains('.') || domain.len() > 200 || !domain.split('.').all(label) {
        return Err(wrong());
    }
    if EVERYBODYS.contains(&domain.as_str()) {
        return Err(unprocessable(
            "Anyone can have an address at that domain, so it cannot be one organization's.",
        ));
    }
    Ok(domain)
}
