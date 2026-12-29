//! Writing people down: making accounts, giving roles, and handing an account to whoever owns its
//! address.
//!
//! All of it runs in the caller's transaction.

use crate::engine::{Error, Result, events::Events};
use ax1s_db::{Executor, Record, sql};
use serde_json::{Value, json};

use super::{
    fields::{made_up_username, new_id},
    user::User,
};
use crate::auth::{
    config::{self, Settings},
    service::unprocessable,
};

/// Someone to be made.
#[derive(Default)]
pub struct New {
    pub id: Option<String>,
    pub email: Option<String>,
    pub password_hash: Option<String>,
    pub username: Option<String>,
    /// Left out when someone else has it.
    pub phone: Option<String>,
    pub name: String,
    pub avatar_url: Option<String>,
    pub user_metadata: Value,
    pub app_metadata: Value,
    pub verified: bool,
    pub anonymous: bool,
    /// Instead of the project's usual ones.
    pub roles: Option<Vec<String>>,
    pub method: String,
}

/// The answer when an address has an account already.
pub fn taken() -> Error {
    Error::conflict("This address cannot be used to sign up. Sign in, or ask for a new password.")
        .code("email_taken")
}

/// Makes the account and says so. Wake the events after the transaction is committed.
///
/// A username that is taken gives way to a made-up one. An address that is taken is refused.
pub async fn create(
    db: &dyn Executor,
    settings: &Settings,
    new: New,
    actor: Option<&str>,
) -> Result<User> {
    let id = new.id.unwrap_or_else(new_id);
    let object = |v: Value| if v.is_object() { v } else { json!({}) };
    let made_up = made_up_username(new.email.as_deref().unwrap_or("guest"));
    // a username someone else took meanwhile gives way; an address does not
    let made = db
        .run(sql!("INSERT INTO auth.users (id, email, username, name, avatar_url, password, \
                password_changed_at, email_verified_at, user_metadata, app_metadata, \
                anonymous, phone) SELECT {id}, {new.email}, CASE WHEN {new.username}::text IS NULL \
                OR EXISTS (SELECT 1 FROM auth.users WHERE lower(username) = {new.username}) THEN {made_up} ELSE \
                {new.username} END, {new.name}, {new.avatar_url}, {new.password_hash}::text, CASE WHEN {new.password_hash}::text IS NOT NULL THEN now() END, \
                CASE WHEN {new.verified}::bool THEN now() END, {object(new.user_metadata)}::jsonb, {object(new.app_metadata)}::jsonb, {new.anonymous}::bool, \
                (SELECT {new.phone}::text WHERE NOT EXISTS (SELECT 1 FROM auth.users WHERE phone = {new.phone})) \
                ON CONFLICT (lower(email)) DO NOTHING"))
        .await?;
    if made == 0 {
        return Err(taken());
    }
    if !new.anonymous {
        set_roles(db, &id, new.roles.as_deref().unwrap_or(&settings.default_roles)).await?;
    }
    Events::emit(
        db,
        "auth.user.created",
        &json!({
            "user_id": id,
            "email": new.email,
            "name": new.name,
            "method": new.method,
            "anonymous": new.anonymous,
        }),
        actor.or(Some(&id)),
        0,
    )
    .await?;
    User::by_id(db, &id).await?.ok_or_else(|| Error::internal("a new account is not there"))
}

/// Gives someone exactly these roles. Keys that name no role are left out: see [`roles_exist`].
pub async fn set_roles(db: &dyn Executor, user: &str, roles: &[String]) -> Result<()> {
    db.run(sql!("DELETE FROM auth.user_roles WHERE user_id = {user} AND NOT role = ANY({roles})"))
        .await?;
    db.run(sql!(
        "INSERT INTO auth.user_roles (user_id, role) \
                SELECT {user}, key FROM auth.roles \
                WHERE key = ANY({roles}) ON CONFLICT DO NOTHING"
    ))
    .await?;
    Ok(())
}

/// Refuses a list with a role the project does not have.
pub async fn roles_exist(db: &dyn Executor, roles: &[String]) -> Result<()> {
    if roles.is_empty() {
        return Ok(());
    }
    let missing: Vec<String> = db
        .values(sql!(
            "SELECT w FROM unnest({roles}::text[]) w \
                WHERE NOT EXISTS (SELECT 1 FROM auth.roles WHERE key = w)"
        ))
        .await?;
    if missing.is_empty() {
        Ok(())
    } else {
        Err(unprocessable(format!("There is no role called {}.", missing.join(", "))))
    }
}

/// Someone proved an address is theirs that nobody had proved before. Whoever made the account may
/// be someone else, so the ways in they left go: the password, linked providers and passkeys.
///
/// End their sessions too when this gives back `true`.
pub async fn claim(db: &dyn Executor, user: &str) -> Result<bool> {
    let claimed = db
        .run(sql!(
            "UPDATE auth.users SET email_verified_at = now(), password = NULL, \
                updated_at = now() WHERE id = {user} \
                AND email_verified_at IS NULL"
        ))
        .await?
        == 1;
    if claimed {
        db.run(sql!("DELETE FROM auth.identities WHERE user_id = {user}")).await?;
        db.run(sql!("DELETE FROM auth.passkeys WHERE user_id = {user}")).await?;
        Events::emit(db, "auth.user.verified", &json!({"user_id": user}), Some(user), 0).await?;
    }
    Ok(claimed)
}

/// Refuses taking away the last way into an account. Hold the account's row while asking.
pub async fn has_way_in(db: &dyn Executor, user: &str) -> Result<()> {
    let left: bool = db
        .value(sql!(
            "SELECT password IS NOT NULL OR EXISTS (SELECT 1 FROM auth.identities WHERE \
                user_id = {user}) OR EXISTS (SELECT 1 FROM auth.passkeys WHERE user_id = {user}) \
                FROM auth.users WHERE id = {user}"
        ))
        .await?;
    if left {
        Ok(())
    } else {
        Err(Error::conflict("Choose a password first: this is the only way you can sign in.")
            .code("last_way_in"))
    }
}

/// Makes a guest a full account, once. A guest who has become one meanwhile, or an address that is
/// taken, is refused.
pub async fn full_account(
    db: &dyn Executor,
    settings: &config::Settings,
    user: &str,
    email: &str,
    hash: Option<&str>,
    name: Option<&str>,
    verified: bool,
) -> Result<()> {
    let free = db
        .maybe::<Record>(sql!("SELECT 1 FROM auth.users WHERE lower(email) = {email}"))
        .await?
        .is_none();
    let done = free
        && db
            .run(sql!("UPDATE auth.users SET anonymous = false, email = {email}, password = {hash}, \
                    password_changed_at = CASE WHEN {hash}::text IS NOT NULL THEN now() END, \
                    name = coalesce({name}, name), email_verified_at = CASE WHEN {verified} THEN now() END, \
                    updated_at = now() WHERE id = {user} \
                    AND anonymous"))
            .await
            .map_err(|e| {
                if e.code_str() == "unique" { taken() } else { e.into() }
            })?
            == 1;
    if !done {
        return Err(taken());
    }
    set_roles(db, user, &settings.default_roles).await?;
    Events::emit(
        db,
        "auth.user.upgraded",
        &json!({"user_id": user, "email": email}),
        Some(user),
        0,
    )
    .await?;
    Ok(())
}
