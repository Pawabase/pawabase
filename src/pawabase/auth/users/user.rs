//! A person of the project, and how they are shown.

use crate::engine::{Caller, Error, Result};
use ax1s_db::{Executor, Record, Sql};
use chrono::{DateTime, Utc};

use crate::auth::signup::{Form, phone};
use serde_json::{Map, Value, json};

/// Someone with an account, with everything their token and their profile need.
pub struct User {
    pub id: String,
    pub email: Option<String>,
    pub username: String,
    pub name: String,
    pub avatar_url: Option<String>,
    pub password: Option<String>,
    pub email_verified_at: Option<DateTime<Utc>>,
    pub user_metadata: Value,
    pub app_metadata: Value,
    pub anonymous: bool,
    pub blocked_at: Option<DateTime<Utc>>,
    pub created_at: DateTime<Utc>,
    pub last_sign_in_at: Option<DateTime<Utc>>,
    pub roles: Vec<String>,
    pub permissions: Vec<String>,
    pub mfa: bool,
    pub identities: Value,
    pub phone: Option<String>,
    pub password_changed_at: Option<DateTime<Utc>>,
}

impl User {
    /// From a row of [`SELECT`].
    pub fn read(row: &Record) -> Self {
        Self {
            id: row.get(0),
            email: row.get(1),
            username: row.get(2),
            name: row.get(3),
            avatar_url: row.get(4),
            password: row.get(5),
            email_verified_at: row.get(6),
            user_metadata: row.get(7),
            app_metadata: row.get(8),
            anonymous: row.get(9),
            blocked_at: row.get(10),
            created_at: row.get(11),
            last_sign_in_at: row.get(12),
            roles: row.get(13),
            permissions: row.get(14),
            mfa: row.get(15),
            identities: row.get(16),
            phone: row.get(17),
            password_changed_at: row.get(18),
        }
    }

    /// By their id.
    pub async fn by_id(db: &dyn Executor, id: &str) -> Result<Option<Self>> {
        Ok(db
            .maybe::<Record>(Sql::numbered(format!("{SELECT} WHERE u.id = $1"), &[&id]))
            .await?
            .as_ref()
            .map(Self::read))
    }

    /// By their address, which must be in small letters already: see `email`.
    pub async fn by_email(db: &dyn Executor, email: &str) -> Result<Option<Self>> {
        Ok(db
            .maybe::<Record>(Sql::numbered(
                format!("{SELECT} WHERE lower(u.email) = $1"),
                &[&email],
            ))
            .await?
            .as_ref()
            .map(Self::read))
    }

    /// Whoever types this to sign in: an address, or a phone number or username where the project
    /// takes those.
    pub async fn by_login(db: &dyn Executor, form: &Form, given: &str) -> Result<Option<Self>> {
        if given.contains('@') {
            return Self::by_email(db, given).await;
        }
        for (what, column, value) in [
            ("phone", "u.phone", phone(given)),
            ("username", "lower(u.username)", Some(given.to_owned())),
        ] {
            let Some(value) = value.filter(|_| form.signs_in_with(what)) else { continue };
            let sql = format!("{SELECT} WHERE {column} = $1");
            if let Some(row) = db.maybe::<Record>(Sql::numbered(sql, &[&value])).await? {
                return Ok(Some(Self::read(&row)));
            }
        }
        Ok(None)
    }

    /// As apps see them. The password's hash is not in it.
    pub fn view(&self) -> Value {
        json!({
            "id": self.id,
            "email": self.email.as_deref().unwrap_or_default(),
            "username": self.username,
            "phone": self.phone,
            "name": self.name,
            "avatar_url": self.avatar_url,
            "email_verified": self.email_verified_at.is_some(),
            "email_verified_at": self.email_verified_at,
            "user_metadata": self.user_metadata,
            "app_metadata": self.app_metadata,
            "roles": self.roles,
            "mfa_enabled": self.mfa,
            "is_anonymous": self.anonymous,
            "identities": self.identities,
            "created_at": self.created_at,
            "last_sign_in_at": self.last_sign_in_at,
        })
    }

    /// As Studio sees them: also whether they are blocked, have a password, and what they may do.
    pub fn admin_view(&self) -> Value {
        let mut view = self.view();
        view["blocked"] = json!(self.blocked_at.is_some());
        view["blocked_at"] = json!(self.blocked_at);
        view["has_password"] = json!(self.password.is_some());
        view["permissions"] = json!(self.permissions);
        view
    }

    /// Who their token says they are.
    pub fn caller(&self, session: &str, aal: &str) -> Caller {
        Caller {
            kind: "user".into(),
            id: self.id.clone(),
            email: self.email.clone(),
            roles: self.roles.clone(),
            permissions: self.permissions.clone(),
            org: None,
            aal: aal.into(),
            session: session.into(),
            claims: Map::new(),
            profile: Map::new(),
        }
    }

    /// Refuses someone who is blocked.
    pub fn open(&self) -> Result<()> {
        if self.blocked_at.is_some() {
            Err(Error::forbidden("This account is blocked.").code("account_blocked"))
        } else {
            Ok(())
        }
    }
}

/// Everything about people, to put a condition after.
pub const SELECT: &str = "SELECT u.id, u.email, u.username, u.name, u.avatar_url, u.password, \
    u.email_verified_at, u.user_metadata, u.app_metadata, u.anonymous, \
    u.blocked_at, u.created_at, u.last_sign_in_at, \
    ARRAY(SELECT r.role FROM auth.user_roles r WHERE r.user_id = u.id ORDER BY \
    1), ARRAY(SELECT p FROM auth.user_roles ur JOIN auth.roles r ON r.key = \
    ur.role, unnest(r.permissions) p WHERE ur.user_id = u.id UNION SELECT \
    unnest(u.permissions) ORDER BY 1), EXISTS (SELECT 1 FROM auth.mfa_factors f \
    WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL), \
    (SELECT coalesce(jsonb_agg(jsonb_build_object('id', i.id, 'provider', \
    i.provider, 'email', i.email, 'last_sign_in_at', \
    i.last_sign_in_at) ORDER BY i.id), '[]') FROM auth.identities i WHERE \
    i.user_id = u.id), u.phone, u.password_changed_at FROM auth.users u ";
