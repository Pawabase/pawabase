//! The organization that proved the domain of someone's address is its own: whether they join it,
//! and whether they have to sign in through it.

use ax1s_db::{Executor, Record, Sql, sql};
use serde_json::{Value, json};

use super::{COLUMNS, Details, domain_of, note, roles::OWNER, roles_of, seat};
use crate::auth::{config::Settings, service::Svc, users::User};
use crate::engine::{Error, Result};

/// What the methods of organizations' own sign-ins start with, before the name.
pub const SSO: &str = "sso:";

/// Where someone belongs by their address.
pub struct Home {
    pub org: Details,
    pub domain: String,
    /// `off`, `suggest` or `join`.
    pub who_joins: String,
    pub role: String,
    /// Its own sign-in, when that is on, and whether there is no other way.
    pub sso: Option<String>,
    pub required: bool,
}

impl Home {
    /// The one an address belongs to. Whether the address is really theirs is for the caller.
    pub async fn of(db: &dyn Executor, email: Option<&str>) -> Result<Option<Self>> {
        let Some(domain) = email.and_then(domain_of) else { return Ok(None) };
        Self::find(db, "d.domain = $1", &domain).await
    }

    /// One by the organization's slug, with any of its domains.
    pub async fn named(db: &dyn Executor, slug: &str) -> Result<Option<Self>> {
        Self::find(db, "o.slug = $1", slug).await
    }

    async fn find(db: &dyn Executor, which: &str, value: &str) -> Result<Option<Self>> {
        let sql = format!(
            "SELECT {COLUMNS}, d.domain, d.who_joins, d.role, s.name, coalesce(s.required, false) \
                FROM auth.org_domains d JOIN auth.orgs o ON o.id = d.org_id \
                LEFT JOIN auth.sso s ON s.org_id = o.id AND s.enabled \
                WHERE {which} AND d.verified_at IS NOT NULL AND o.suspended_at IS NULL LIMIT 1"
        );
        Ok(db.maybe::<Record>(Sql::numbered(sql, &[&value])).await?.map(|row| Self {
            org: Details::read(&row),
            domain: row.get(9),
            who_joins: row.get(10),
            role: row.get(11),
            sso: row.get(12),
            required: row.get(13),
        }))
    }

    /// Refuses every other way in, where the organization wants its own.
    pub fn allows(&self, method: &str) -> Result<()> {
        match &self.sso {
            Some(name) if self.required && !method.starts_with(SSO) => Err(Error::forbidden(
                format!("{} signs its people in with its own account.", self.org.name),
            )
            .code("sso_required")
            .details(json!({"connection": name, "organization": self.org.slug}))),
            _ => Ok(()),
        }
    }
}

impl Svc {
    /// What someone's address means for signing in: refused when their organization wants another
    /// way, and they become a member when it takes everyone in.
    pub async fn at_home(&self, settings: &Settings, user: &User, method: &str) -> Result<()> {
        let Some(home) = Home::of(&self.app.db, user.email.as_deref()).await? else {
            return Ok(());
        };
        home.allows(method)?;
        if home.who_joins == "join" && user.email_verified_at.is_some() && !method.starts_with(SSO)
        {
            let about = json!({"domain": home.domain});
            // when every seat is taken they still sign in, only not as a member
            if let Err(error) = self.join(settings, &home.org, user, &home.role, about).await
                && error.code != "seat_limit"
            {
                return Err(error);
            }
        }
        Ok(())
    }

    /// Makes someone a member, unless they are. Says whether they were not. A role that is gone
    /// becomes `member`.
    pub async fn join(
        &self,
        settings: &Settings,
        org: &Details,
        user: &User,
        role: &str,
        mut about: Value,
    ) -> Result<bool> {
        let there =
            sql!("SELECT 1 FROM auth.org_members WHERE org_id = {org.id} AND user_id = {user.id}");
        if self.app.db.maybe::<Record>(there).await?.is_some() {
            return Ok(false);
        }
        let roles = roles_of(&self.app.db, &settings.orgs, org.id).await?;
        let known = role != OWNER && roles.iter().any(|known| known.key == role);
        let role = if known { role } else { "member" };
        let tx = self.app.db.begin().await?;
        tx.run(sql!("SELECT 1 FROM auth.orgs WHERE id = {org.id} FOR UPDATE")).await?;
        seat(&tx, org).await?;
        let made = tx
            .run(sql!(
                "INSERT INTO auth.org_members (org_id, user_id, role) \
                    VALUES ({org.id}, {user.id}, {role}) ON CONFLICT DO NOTHING"
            ))
            .await?;
        if made > 0 {
            about["role"] = json!(role);
            note(&tx, org, user, "member_joined", Some(&user.id), about).await?;
        }
        tx.commit().await?;
        self.app.events.wake();
        Ok(made > 0)
    }
}
