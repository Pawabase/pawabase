//! Writing people down: making accounts, giving roles, and handing an account to whoever owns its
//! address.
//!
//! All of it runs in the caller's transaction.

use deadpool_postgres::GenericClient;
use kernel::{Error, Result, events::Events};
use serde_json::{Value, json};

use super::{
    fields::{made_up_username, new_id},
    user::User,
};
use crate::{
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
    client: &impl GenericClient,
    settings: &Settings,
    new: New,
    actor: Option<&str>,
) -> Result<User> {
    let id = new.id.unwrap_or_else(new_id);
    let object = |v: Value| if v.is_object() { v } else { json!({}) };
    let made_up = made_up_username(new.email.as_deref().unwrap_or("guest"));
    // a username someone else took meanwhile gives way; an address does not
    let made = client
        .execute(
            "INSERT INTO auth.users (id, email, username, name, avatar_url, password, \
                password_changed_at, email_verified_at, user_metadata, app_metadata, \
                anonymous) SELECT $1, $2, CASE WHEN $3::text IS NULL \
                OR EXISTS (SELECT 1 FROM auth.users WHERE lower(username) = $3) THEN $4 ELSE \
                $3 END, $5, $6, $7::text, CASE WHEN $7::text IS NOT NULL THEN now() END, \
                CASE WHEN $8::bool THEN now() END, $9::jsonb, $10::jsonb, $11::bool \
                ON CONFLICT (lower(email)) DO NOTHING",
            &[
                &id,
                &new.email,
                &new.username,
                &made_up,
                &new.name,
                &new.avatar_url,
                &new.password_hash,
                &new.verified,
                &object(new.user_metadata),
                &object(new.app_metadata),
                &new.anonymous,
            ],
        )
        .await?;
    if made == 0 {
        return Err(taken());
    }
    if !new.anonymous {
        set_roles(
            client,
            &id,
            new.roles.as_deref().unwrap_or(&settings.default_roles),
        )
        .await?;
    }
    Events::emit(
        client,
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
    User::by_id(client, &id)
        .await?
        .ok_or_else(|| Error::internal("a new account is not there"))
}

/// Gives someone exactly these roles. Keys that name no role are left out: see [`roles_exist`].
pub async fn set_roles(client: &impl GenericClient, user: &str, roles: &[String]) -> Result<()> {
    client
        .execute(
            "DELETE FROM auth.user_roles WHERE user_id = $1 AND NOT role = ANY($2)",
            &[&user, &roles],
        )
        .await?;
    client
        .execute(
            "INSERT INTO auth.user_roles (user_id, role) \
                SELECT $1, key FROM auth.roles \
                WHERE key = ANY($2) ON CONFLICT DO NOTHING",
            &[&user, &roles],
        )
        .await?;
    Ok(())
}

/// Refuses a list with a role the project does not have.
pub async fn roles_exist(client: &impl GenericClient, roles: &[String]) -> Result<()> {
    if roles.is_empty() {
        return Ok(());
    }
    let missing: Vec<String> = client
        .query(
            "SELECT w FROM unnest($1::text[]) w \
                WHERE NOT EXISTS (SELECT 1 FROM auth.roles WHERE key = w)",
            &[&roles],
        )
        .await?
        .iter()
        .map(|r| r.get(0))
        .collect();
    if missing.is_empty() {
        Ok(())
    } else {
        Err(unprocessable(format!(
            "There is no role called {}.",
            missing.join(", ")
        )))
    }
}

/// Someone proved an address is theirs that nobody had proved before. Whoever made the account may
/// be someone else, so the ways in they left go: the password, linked providers and passkeys.
///
/// End their sessions too when this gives back `true`.
pub async fn claim(client: &impl GenericClient, user: &str) -> Result<bool> {
    let claimed = client
        .execute(
            "UPDATE auth.users SET email_verified_at = now(), password = NULL, \
                updated_at = now() WHERE id = $1 \
                AND email_verified_at IS NULL",
            &[&user],
        )
        .await?
        == 1;
    if claimed {
        client
            .execute("DELETE FROM auth.identities WHERE user_id = $1", &[&user])
            .await?;
        client
            .execute("DELETE FROM auth.passkeys WHERE user_id = $1", &[&user])
            .await?;
        Events::emit(
            client,
            "auth.user.verified",
            &json!({"user_id": user}),
            Some(user),
            0,
        )
        .await?;
    }
    Ok(claimed)
}

/// Refuses taking away the last way into an account. Hold the account's row while asking.
pub async fn has_way_in(client: &impl GenericClient, user: &str) -> Result<()> {
    let left: bool = client
        .query_one(
            "SELECT password IS NOT NULL OR EXISTS (SELECT 1 FROM auth.identities WHERE \
                user_id = $1) OR EXISTS (SELECT 1 FROM auth.passkeys WHERE user_id = $1) \
                FROM auth.users WHERE id = $1",
            &[&user],
        )
        .await?
        .get(0);
    if left {
        Ok(())
    } else {
        Err(
            Error::conflict("Choose a password first: this is the only way you can sign in.")
                .code("last_way_in"),
        )
    }
}

/// Makes a guest a full account, once. A guest who has become one meanwhile, or an address that is
/// taken, is refused.
pub async fn full_account(
    client: &impl deadpool_postgres::GenericClient,
    settings: &config::Settings,
    user: &str,
    email: &str,
    hash: Option<&str>,
    name: Option<&str>,
    verified: bool,
) -> Result<()> {
    let free = client
        .query_opt(
            "SELECT 1 FROM auth.users WHERE lower(email) = $1",
            &[&email],
        )
        .await?
        .is_none();
    let done = free
        && client
            .execute(
                "UPDATE auth.users SET anonymous = false, email = $2, password = $3, \
                    password_changed_at = CASE WHEN $3::text IS NOT NULL THEN now() END, \
                    name = coalesce($4, name), email_verified_at = CASE WHEN $5 THEN now() END, \
                    updated_at = now() WHERE id = $1 \
                    AND anonymous",
                &[&user, &email, &hash, &name, &verified],
            )
            .await
            .map_err(|e| {
                if e.code().is_some_and(|c| c.code() == "23505") {
                    taken()
                } else {
                    e.into()
                }
            })?
            == 1;
    if !done {
        return Err(taken());
    }
    set_roles(client, user, &settings.default_roles).await?;
    Events::emit(
        client,
        "auth.user.upgraded",
        &json!({"user_id": user, "email": email}),
        Some(user),
        0,
    )
    .await?;
    Ok(())
}
