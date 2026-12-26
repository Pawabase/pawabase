//! People: reading, making and showing them.

use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::{Caller, Ctx, Error, Result, events::Events};
use serde_json::{Map, Value, json};
use tokio_postgres::Row;
use crate::{config::Settings, service::{Svc, unprocessable}};

pub struct User {
    pub id: String, pub email: Option<String>, pub username: String, pub name: String, pub avatar_url: Option<String>, pub password: Option<String>, pub email_verified_at: Option<DateTime<Utc>>,
    pub user_metadata: Value, pub app_metadata: Value, pub anonymous: bool, pub blocked_at: Option<DateTime<Utc>>, pub created_at: DateTime<Utc>, pub last_sign_in_at: Option<DateTime<Utc>>,
    pub roles: Vec<String>, pub permissions: Vec<String>, pub mfa: bool, pub identities: Value,
}
/// Everything about people, to put a condition after.
pub const SELECT: &str = "SELECT u.id, u.email, u.username, u.name, u.avatar_url, u.password, u.email_verified_at, u.user_metadata, u.app_metadata, u.anonymous, u.blocked_at, u.created_at, u.last_sign_in_at,
  ARRAY(SELECT r.role FROM auth.user_roles r WHERE r.user_id = u.id ORDER BY 1),
  ARRAY(SELECT p FROM auth.user_roles ur JOIN auth.roles r ON r.key = ur.role, unnest(r.permissions) p WHERE ur.user_id = u.id UNION SELECT unnest(u.permissions) ORDER BY 1),
  EXISTS (SELECT 1 FROM auth.mfa_factors f WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL),
  (SELECT coalesce(jsonb_agg(jsonb_build_object('id', i.id, 'provider', i.provider, 'email', i.email, 'last_sign_in_at', i.last_sign_in_at) ORDER BY i.id), '[]') FROM auth.identities i WHERE i.user_id = u.id)
  FROM auth.users u ";

impl User {
    pub fn read(r: &Row) -> Self {
        Self { id: r.get(0), email: r.get(1), username: r.get(2), name: r.get(3), avatar_url: r.get(4), password: r.get(5), email_verified_at: r.get(6), user_metadata: r.get(7), app_metadata: r.get(8), anonymous: r.get(9),
            blocked_at: r.get(10), created_at: r.get(11), last_sign_in_at: r.get(12), roles: r.get(13), permissions: r.get(14), mfa: r.get(15), identities: r.get(16) }
    }
    pub async fn by_id(client: &impl GenericClient, id: &str) -> Result<Option<Self>> { Ok(client.query_opt(&client.prepare_cached(&format!("{SELECT} WHERE u.id = $1")).await?, &[&id]).await?.as_ref().map(Self::read)) }
    pub async fn by_email(client: &impl GenericClient, email: &str) -> Result<Option<Self>> { Ok(client.query_opt(&client.prepare_cached(&format!("{SELECT} WHERE lower(u.email) = $1")).await?, &[&email]).await?.as_ref().map(Self::read)) }
    /// As apps see them.
    pub fn view(&self) -> Value {
        json!({
            "id": self.id, "email": self.email.as_deref().unwrap_or_default(), "username": self.username, "name": self.name, "avatar_url": self.avatar_url, "email_verified": self.email_verified_at.is_some(),
            "email_verified_at": self.email_verified_at, "user_metadata": self.user_metadata, "app_metadata": self.app_metadata, "roles": self.roles, "mfa_enabled": self.mfa, "is_anonymous": self.anonymous,
            "identities": self.identities, "created_at": self.created_at, "last_sign_in_at": self.last_sign_in_at,
        })
    }
    /// As Studio sees them.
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
        Caller { kind: "user".into(), id: self.id.clone(), email: self.email.clone(), roles: self.roles.clone(), permissions: self.permissions.clone(), org: None, aal: aal.into(), session: session.into(), claims: Map::new() }
    }
    pub fn open(&self) -> Result<()> { if self.blocked_at.is_some() { Err(Error::forbidden("This account is blocked.").code("account_blocked")) } else { Ok(()) } }
}

/// An address as it is kept and compared. Plain letters only: look-alikes must not be taken for each other.
pub fn email(given: &str) -> Result<String> {
    let email = given.trim().to_ascii_lowercase();
    let good = email.len() <= 254 && email.bytes().all(|b| b.is_ascii_graphic() && !b"<>()[]\\,;:\"".contains(&b)) && email.split_once('@').is_some_and(|(name, domain)| {
        !name.is_empty() && name.len() <= 64 && !name.starts_with('.') && !name.ends_with('.') && !domain.contains('@') && domain.contains('.') && domain.split('.').all(|part| !part.is_empty() && part.len() <= 63 && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-'))
    });
    if good { Ok(email) } else { Err(unprocessable("A valid email address is needed.").code("invalid_email").details(json!([{"field": "email", "message": "must be a valid email address"}]))) }
}
pub fn name(given: &str) -> Result<String> {
    let name = given.trim();
    if name.chars().count() > 200 || name.chars().any(char::is_control) { return Err(unprocessable("A name has at most 200 characters.")); }
    Ok(name.into())
}
pub fn metadata(value: &Value) -> Result<&Map<String, Value>> {
    let map = value.as_object().ok_or_else(|| unprocessable("Profile data is an object."))?;
    if value.to_string().len() > 32 << 10 { return Err(unprocessable("Profile data takes at most 32 KB.")); }
    Ok(map)
}
pub fn avatar(url: &str) -> Result<Option<String>> {
    if url.is_empty() { return Ok(None); }
    if url.len() > 2000 || !url::Url::parse(url).is_ok_and(|u| matches!(u.scheme(), "https" | "http")) { return Err(unprocessable("A picture is a web address.")); }
    Ok(Some(url.into()))
}
pub fn username(given: &str) -> Result<String> {
    let name = given.trim().to_ascii_lowercase();
    if !(2..=40).contains(&name.len()) || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b)) { return Err(unprocessable("A username is 2 to 40 letters, digits, dots, dashes and underscores.").details(json!([{"field": "username", "message": "must be 2 to 40 letters, digits, dots, dashes and underscores"}]))); }
    Ok(name)
}
/// One nobody chose. Always with something random, so it does not tell who else is here.
pub fn made_up_username(email: &str) -> String {
    let base: String = email.split('@').next().unwrap_or_default().chars().filter(|c| c.is_ascii_alphanumeric() || "._-".contains(*c)).take(24).collect();
    format!("{}.{}", if base.is_empty() { "user" } else { &base }, hex_word())
}
fn hex_word() -> String { format!("{:010x}", rand::random::<u64>() >> 24) }
pub fn new_id() -> String { uuid::Uuid::new_v4().to_string() }

/// Someone to be made.
#[derive(Default)]
pub struct New { pub id: Option<String>, pub email: Option<String>, pub password_hash: Option<String>, pub username: Option<String>, pub name: String, pub avatar_url: Option<String>, pub user_metadata: Value, pub app_metadata: Value, pub verified: bool, pub anonymous: bool, /// Instead of the project's usual ones.
    pub roles: Option<Vec<String>>, pub method: String }

pub fn taken() -> Error { Error::conflict("This address cannot be used to sign up. Sign in, or ask for a new password.").code("email_taken") }

/// Makes the account and says so. Runs in the caller's transaction; wake the events after it is committed.
pub async fn create(client: &impl GenericClient, settings: &Settings, new: New, actor: Option<&str>) -> Result<User> {
    let id = new.id.unwrap_or_else(new_id);
    let object = |v: Value| if v.is_object() { v } else { json!({}) };
    let made_up = made_up_username(new.email.as_deref().unwrap_or("guest"));
    // a username someone else took meanwhile gives way; an address does not
    let made = client.execute("INSERT INTO auth.users (id, email, username, name, avatar_url, password, password_changed_at, email_verified_at, user_metadata, app_metadata, anonymous)
        SELECT $1, $2, CASE WHEN $3::text IS NULL OR EXISTS (SELECT 1 FROM auth.users WHERE lower(username) = $3) THEN $4 ELSE $3 END, $5, $6, $7::text, CASE WHEN $7::text IS NOT NULL THEN now() END, CASE WHEN $8::bool THEN now() END, $9::jsonb, $10::jsonb, $11::bool
        ON CONFLICT (lower(email)) DO NOTHING",
        &[&id, &new.email, &new.username, &made_up, &new.name, &new.avatar_url, &new.password_hash, &new.verified, &object(new.user_metadata), &object(new.app_metadata), &new.anonymous]).await?;
    if made == 0 { return Err(taken()); }
    if !new.anonymous { set_roles(client, &id, new.roles.as_deref().unwrap_or(&settings.default_roles)).await?; }
    Events::emit(client, "auth.user.created", &json!({"user_id": id, "email": new.email, "name": new.name, "method": new.method, "anonymous": new.anonymous}), actor.or(Some(&id)), 0).await?;
    User::by_id(client, &id).await?.ok_or_else(|| Error::internal("a new account is not there"))
}
pub async fn set_roles(client: &impl GenericClient, user: &str, roles: &[String]) -> Result<()> {
    client.execute("DELETE FROM auth.user_roles WHERE user_id = $1 AND NOT role = ANY($2)", &[&user, &roles]).await?;
    client.execute("INSERT INTO auth.user_roles (user_id, role) SELECT $1, key FROM auth.roles WHERE key = ANY($2) ON CONFLICT DO NOTHING", &[&user, &roles]).await?;
    Ok(())
}
pub async fn roles_exist(client: &impl GenericClient, roles: &[String]) -> Result<()> {
    if roles.is_empty() { return Ok(()); }
    let missing: Vec<String> = client.query("SELECT w FROM unnest($1::text[]) w WHERE NOT EXISTS (SELECT 1 FROM auth.roles WHERE key = w)", &[&roles]).await?.iter().map(|r| r.get(0)).collect();
    if missing.is_empty() { Ok(()) } else { Err(unprocessable(format!("There is no role called {}.", missing.join(", ")))) }
}
/// Someone proved an address is theirs that nobody had proved before. Whoever made the account may be someone else, so the ways in they left go.
/// End their sessions too when it says so.
pub async fn claim(client: &impl GenericClient, user: &str) -> Result<bool> {
    let claimed = client.execute("UPDATE auth.users SET email_verified_at = now(), password = NULL, updated_at = now() WHERE id = $1 AND email_verified_at IS NULL", &[&user]).await? == 1;
    if claimed {
        client.execute("DELETE FROM auth.identities WHERE user_id = $1", &[&user]).await?;
        client.execute("DELETE FROM auth.passkeys WHERE user_id = $1", &[&user]).await?;
        Events::emit(client, "auth.user.verified", &json!({"user_id": user}), Some(user), 0).await?;
    }
    Ok(claimed)
}
/// Refuses taking away the last way into an account. Hold the account's row while asking.
pub async fn has_way_in(client: &impl GenericClient, user: &str) -> Result<()> {
    let left: bool = client.query_one("SELECT password IS NOT NULL OR EXISTS (SELECT 1 FROM auth.identities WHERE user_id = $1) OR EXISTS (SELECT 1 FROM auth.passkeys WHERE user_id = $1) FROM auth.users WHERE id = $1", &[&user]).await?.get(0);
    if left { Ok(()) } else { Err(Error::conflict("Choose a password first: this is the only way you can sign in.").code("last_way_in")) }
}

impl Svc {
    /// The person whose token this is, as they are now: the session must still be there.
    pub async fn me(&self, client: &impl GenericClient, ctx: &Ctx) -> Result<User> {
        let caller = ctx.user()?;
        let live = client.query_opt(&client.prepare_cached("SELECT 1 FROM auth.sessions WHERE id = $1 AND user_id = $2 AND ended_at IS NULL AND expires_at > now()").await?, &[&caller.session, &caller.id]).await?;
        let user = if live.is_some() { User::by_id(client, &caller.id).await? } else { None };
        let user = user.ok_or_else(|| Error::unauthorized("This session has ended.").code("session_ended"))?;
        user.open()?;
        Ok(user)
    }
    /// Changing how an account is signed in to takes its second step, when it has one.
    pub fn second_step(&self, ctx: &Ctx, user: &User) -> Result<()> {
        if user.mfa && ctx.user()?.aal != "aal2" { return Err(Error::forbidden("Confirm your second step first.").code("mfa_needed")); }
        Ok(())
    }
}
