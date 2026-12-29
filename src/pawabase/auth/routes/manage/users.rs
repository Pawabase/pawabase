//! People, as Studio and the project's own servers see and change them.

use crate::engine::Json;
use crate::engine::{Admin, Error, Result, app::audit, events::Events};
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Query, Status, delete, get, patch, post, routes};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    codes,
    passwords::keep_old,
    routes::manage::{list::listed, user_change::UserChange},
    service::{Body, Paging, Svc, like, unprocessable},
    sessions,
    signup::phone,
    users::{self, New, SELECT, User},
};

/// The answer when there is no such person.
pub fn nobody() -> Error {
    Error::not_found("There is no such person.")
}

/// A phone number as it is kept, or nothing for an empty one.
fn number(given: &str) -> Result<Option<String>> {
    if given.trim().is_empty() {
        return Ok(None);
    }
    phone(given).map(Some).ok_or_else(|| unprocessable("A valid phone number is needed."))
}

/// What the list can be narrowed down to.
#[derive(Deserialize)]
pub struct FindUsers {
    q: Option<String>,
    role: Option<String>,
    provider: Option<String>,
    blocked: Option<bool>,
    #[serde(flatten)]
    paging: Paging,
}

/// `GET /auth/v1/manage/users`: a page of people, newest first.
#[get("/auth/v1/manage/users")]
pub async fn list_users(svc: Svc, _: Admin, Query(find): Query<FindUsers>) -> Result<Json<Value>> {
    let (page, per_page) = find.paging.read();
    let q = find.q.as_deref().map(str::trim).filter(|q| !q.is_empty());
    let which = "WHERE ($1::text IS NULL OR u.email ILIKE $1 OR u.name ILIKE $1 OR u.username \
        ILIKE $1 OR u.phone ILIKE $1 OR u.id = $2) AND ($3::text IS NULL OR EXISTS (SELECT 1 FROM \
        auth.user_roles r WHERE r.user_id = u.id AND r.role = $3)) \
        AND ($4::text IS NULL OR EXISTS (SELECT 1 FROM auth.identities i WHERE \
        i.user_id = u.id AND i.provider = $4)) \
        AND ($5::bool IS NULL OR (u.blocked_at IS NOT NULL) = $5)";
    let (pattern, id) = (q.map(like), q.unwrap_or_default());
    let db = &svc.app.db;
    let total: i64 = db
        .value(Sql::numbered(
            format!("SELECT count(*) FROM auth.users u {which}"),
            &[&pattern, &id, &find.role, &find.provider, &find.blocked],
        ))
        .await?;
    let rows = db
        .all::<Record>(Sql::numbered(
            format!("{SELECT} {which} ORDER BY u.created_at DESC, u.id LIMIT $6 OFFSET $7"),
            &[
                &pattern,
                &id,
                &find.role,
                &find.provider,
                &find.blocked,
                &per_page,
                &((page - 1) * per_page),
            ],
        ))
        .await?;
    Ok(listed(rows.iter().map(|row| User::read(row).admin_view()).collect(), page, per_page, total))
}

/// `POST /auth/v1/manage/users`: makes one, without a mail.
#[post("/auth/v1/manage/users")]
pub async fn create_user(
    svc: Svc,
    ctx: Admin,
    Body(new): Body<UserChange>,
) -> Result<(Status, Json<Value>)> {
    new.check()?;
    let settings = svc.settings().await?;
    let email = users::email(new.email.as_deref().unwrap_or_default())?;
    let hash = new.hash(&svc, &settings, &email, None).await?;
    let db = &svc.app.db;
    let tx = db.begin().await?;
    if let Some(roles) = &new.roles {
        users::roles_exist(&tx, roles).await?;
    }
    let user = users::create(
        &tx,
        &settings,
        New {
            email: Some(email.clone()),
            password_hash: hash,
            username: new.username.as_deref().map(users::username).transpose()?,
            phone: new.phone.as_deref().map(number).transpose()?.flatten(),
            name: users::name(new.name.as_deref().unwrap_or_default())?,
            avatar_url: new.avatar_url.as_deref().map(users::avatar).transpose()?.flatten(),
            user_metadata: new.user_metadata.unwrap_or_default(),
            app_metadata: new.app_metadata.unwrap_or_default(),
            verified: new.email_verified.unwrap_or(false),
            roles: new.roles,
            method: "admin".into(),
            ..Default::default()
        },
        ctx.actor(),
    )
    .await
    .map_err(|e| {
        if e.code == "email_taken" {
            Error::conflict("Someone has that address already.").code("email_taken")
        } else {
            e
        }
    })?;
    if new.blocked == Some(true) {
        tx.run(sql!("UPDATE auth.users SET blocked_at = now() WHERE id = {user.id}")).await?;
    }
    audit(&tx, &ctx, "user.created", &user.id, json!({"email": email})).await?;
    let user = User::by_id(&tx, &user.id).await?.ok_or_else(nobody)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((Status::CREATED, Json(user.admin_view())))
}

/// `GET /auth/v1/manage/users/{id}`: one of them.
#[get("/auth/v1/manage/users/{id}")]
pub async fn read_user(svc: Svc, _: Admin, id: String) -> Result<Json<Value>> {
    Ok(Json(User::by_id(&svc.app.db, &id).await?.ok_or_else(nobody)?.admin_view()))
}

/// `PATCH /auth/v1/manage/users/{id}`: changes one. A new password or a block ends their sessions.
#[patch("/auth/v1/manage/users/{id}")]
pub async fn change_user(
    svc: Svc,
    ctx: Admin,
    id: String,
    Body(change): Body<UserChange>,
) -> Result<Json<Value>> {
    change.check()?;
    let settings = svc.settings().await?;
    let before = User::by_id(&svc.app.db, &id).await?.ok_or_else(nobody)?;
    let email = change
        .email
        .as_deref()
        .map(users::email)
        .transpose()?
        .filter(|e| Some(e) != before.email.as_ref());
    if before.anonymous && (email.is_some() || change.password.is_some()) {
        return Err(Error::conflict("A guest makes a full account themselves.").code("anonymous"));
    }
    let hash = change
        .hash(
            &svc,
            &settings,
            email.as_deref().or(before.email.as_deref()).unwrap_or_default(),
            Some(&before),
        )
        .await?;
    let (name, username, avatar) = (
        change.name.as_deref().map(users::name).transpose()?,
        change.username.as_deref().map(users::username).transpose()?,
        change.avatar_url.as_deref().map(users::avatar).transpose()?,
    );
    let db = &svc.app.db;
    let tx = db.begin().await?;
    let phone = change.phone.as_deref().map(number).transpose()?;
    if hash.is_some() {
        keep_old(&tx, &settings, &id).await?;
    }
    // a new address is not confirmed because the old one was
    let verified = change.email_verified.or(email.is_some().then_some(false));
    let done = tx
        .run(sql!("UPDATE auth.users SET email = coalesce({email}, email), name = coalesce({name}, \
                name), username = coalesce({username}, username), avatar_url = CASE WHEN {avatar.is_some()} THEN {avatar.flatten()} \
                ELSE avatar_url END, phone = CASE WHEN {phone.is_some()} THEN {phone.clone().flatten()} ELSE phone END, app_metadata = coalesce({change.app_metadata}, app_metadata), \
                user_metadata = coalesce({change.user_metadata}, user_metadata), password = coalesce({hash}, \
                password), password_changed_at = CASE WHEN {hash}::text IS NOT NULL THEN now() \
                ELSE password_changed_at END, email_verified_at = CASE {verified}::bool WHEN true \
                THEN coalesce(CASE WHEN {email}::text IS NULL THEN email_verified_at END, \
                now()) WHEN false THEN NULL ELSE email_verified_at END, \
                blocked_at = CASE {change.blocked}::bool WHEN true THEN coalesce(blocked_at, \
                now()) WHEN false THEN NULL ELSE blocked_at END, updated_at = now() \
                WHERE id = {id}"))
        .await
        .map_err(|e| {
            if e.code_str() == "unique" {
                Error::conflict("Someone has that address, username or phone number already.")
                    .code("already_exists")
            } else {
                e.into()
            }
        })?;
    if done == 0 {
        return Err(nobody());
    }
    if let Some(roles) = &change.roles {
        users::roles_exist(&tx, roles).await?;
        users::set_roles(&tx, &id, roles).await?;
    }
    if email.is_some() || hash.is_some() || change.blocked == Some(true) {
        codes::void(&tx, &id, before.email.as_deref()).await?;
    }
    let over = if hash.is_some() || change.blocked == Some(true) {
        sessions::end_all(&tx, &id).await?
    } else {
        Default::default()
    };
    let changed: Vec<&str> = [
        (email.is_some(), "email"),
        (hash.is_some(), "password"),
        (name.is_some(), "name"),
        (username.is_some(), "username"),
        (change.avatar_url.is_some(), "avatar_url"),
        (phone.is_some(), "phone"),
        (change.roles.is_some(), "roles"),
        (change.app_metadata.is_some(), "app_metadata"),
        (change.user_metadata.is_some(), "user_metadata"),
        (change.blocked.is_some(), "blocked"),
        (change.email_verified.is_some(), "email_verified"),
    ]
    .into_iter()
    .filter(|(yes, _)| *yes)
    .map(|(_, what)| what)
    .collect();
    audit(
        &tx,
        &ctx,
        "user.changed",
        &id,
        json!({"changed": changed, "roles": change.roles, "blocked": change.blocked}),
    )
    .await?;
    Events::emit(
        &tx,
        "auth.user.updated",
        &json!({"user_id": id, "changed": changed}),
        ctx.actor(),
        0,
    )
    .await?;
    let user = User::by_id(&tx, &id).await?.ok_or_else(nobody)?;
    tx.commit().await?;
    drop(db);
    svc.ended(over).await?;
    if hash.is_some()
        && let Some(email) = &user.email
    {
        svc.forgive("password", email);
    }
    if change.blocked.is_some() || change.roles.is_some() {
        svc.keys_changed().await?;
    }
    svc.app.events.wake();
    Ok(Json(user.admin_view()))
}

/// `DELETE /auth/v1/manage/users/{id}`: deletes one, with everything that is theirs here.
#[delete("/auth/v1/manage/users/{id}")]
pub async fn delete_user(svc: Svc, ctx: Admin, id: String) -> Result<Status> {
    let db = &svc.app.db;
    let tx = db.begin().await?;
    let over = sessions::end_all(&tx, &id).await?;
    let row = tx
        .maybe::<Record>(sql!("DELETE FROM auth.users WHERE id = {id} RETURNING email"))
        .await?
        .ok_or_else(nobody)?;
    let email: Option<String> = row.get(0);
    audit(&tx, &ctx, "user.deleted", &id, json!({"email": email})).await?;
    Events::emit(&tx, "auth.user.deleted", &json!({"user_id": id, "email": email}), ctx.actor(), 0)
        .await?;
    tx.commit().await?;
    drop(db);
    svc.ended(over).await?;
    svc.keys_changed().await?;
    svc.app.events.wake();
    Ok(Status::NO_CONTENT)
}
