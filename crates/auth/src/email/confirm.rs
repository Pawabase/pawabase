//! An address turns out to be someone's: they opened a link or typed a code from its mail.

use kernel::{Ctx, Error, Result, events::Events};
use serde_json::{Value, json};

use crate::{
    codes::{self, Code, spent},
    hooks,
    service::Svc,
    sessions::{self, Proof},
    users::{self, New, User, full_account},
};

/// The address of a sign-up, or of an account, is confirmed. A sign-up becomes an account only
/// here.
pub async fn verified(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    let settings = svc.settings().await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let code = match codes::take(&tx, codes::SIGNUP, token).await {
        Ok(code) => Ok(code),
        Err(_) => codes::take(&tx, codes::VERIFY, token).await.map(|c| Code {
            data: Value::Null,
            ..c
        }),
    }?;
    let email = code.email.clone().ok_or_else(spent)?;
    let text = |name: &str| {
        code.data
            .get(name)
            .and_then(Value::as_str)
            .map(str::to_owned)
    };
    let user = match (&code.user_id, code.data.is_null()) {
        (Some(id), true) => {
            if tx
                .execute(
                    "UPDATE auth.users SET email_verified_at = coalesce(email_verified_at, \
                        now()), updated_at = now() WHERE id = $1 \
                        AND lower(email) = $2",
                    &[id, &email],
                )
                .await?
                == 0
            {
                return Err(spent());
            }
            Events::emit(
                &tx,
                "auth.user.verified",
                &json!({"user_id": id}),
                Some(id),
                0,
            )
            .await?;
            id.clone()
        }
        (Some(guest), false) => {
            full_account(
                &tx,
                &settings,
                guest,
                &email,
                text("password").as_deref(),
                text("name").as_deref(),
                true,
            )
            .await
            .map_err(gone)?;
            guest.clone()
        }
        (None, _) => {
            users::create(
                &tx,
                &settings,
                New {
                    id: text("id"),
                    email: Some(email),
                    password_hash: text("password"),
                    username: text("username"),
                    name: text("name").unwrap_or_default(),
                    user_metadata: code.data["user_metadata"].clone(),
                    verified: true,
                    method: "password".into(),
                    ..Default::default()
                },
                None,
            )
            .await
            .map_err(gone)?
            .id
        }
    };
    tx.commit().await?;
    let user = User::by_id(&client, &user).await?.ok_or_else(spent)?;
    drop(client);
    svc.app.events.wake();
    svc.sign_in_whole(
        ctx,
        &user,
        Proof {
            method: "email_verification",
            aal: "aal1",
            org: None,
        },
        "Your address is confirmed.",
    )
    .await
}

/// Someone else took the address in the meantime.
fn gone(error: Error) -> Error {
    if error.code == "email_taken" {
        spent()
    } else {
        error
    }
}

/// Refuses when links to sign in with are turned off.
pub async fn magic_on(svc: &Svc) -> Result<()> {
    if svc.settings().await?.methods.magic_link {
        Ok(())
    } else {
        Err(Error::forbidden("Sign-in links are turned off.").code("magic_link_disabled"))
    }
}

/// Refuses when codes to sign in with are turned off.
pub async fn code_on(svc: &Svc) -> Result<()> {
    if svc.settings().await?.methods.email_code {
        Ok(())
    } else {
        Err(Error::forbidden("Sign-in codes are turned off.").code("email_code_disabled"))
    }
}

/// Signs in with the token from a link.
pub async fn by_link(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    magic_on(svc).await?;
    let code = codes::take(&svc.app.db().await?, codes::MAGIC, token).await?;
    owner(svc, ctx, code, "magic_link").await
}

/// Signs in whoever an address belongs to, making an account when there is none and the mail was
/// asked for that.
pub async fn owner(svc: &Svc, ctx: &Ctx, code: Code, method: &str) -> Result<Value> {
    let settings = svc.settings().await?;
    let email = code.email.ok_or_else(spent)?;
    let known = User::by_email(&svc.app.db().await?, &email).await?;
    let user = match known {
        Some(user) => {
            user.open()?;
            if user.email_verified_at.is_some() {
                user
            } else {
                proved(svc, &user.id).await?
            }
        }
        None => {
            if code.data["create"] != json!(true) || !settings.signup_enabled {
                return Err(spent());
            }
            hooks::before_signup(
                settings.hooks.before_signup.as_deref(),
                json!({
                    "email": email,
                    "name": "",
                    "user_metadata": {},
                    "method": method,
                    "ip": ctx.ip,
                }),
            )
            .await?;
            let mut client = svc.app.db().await?;
            let tx = client.transaction().await?;
            let user = users::create(
                &tx,
                &settings,
                New {
                    email: Some(email),
                    verified: true,
                    method: method.into(),
                    ..Default::default()
                },
                None,
            )
            .await
            .map_err(gone)?;
            tx.commit().await?;
            svc.app.events.wake();
            user
        }
    };
    svc.sign_in(
        ctx,
        &user,
        Proof {
            method,
            aal: "aal1",
            org: None,
        },
    )
    .await
}

/// Someone showed that an address nobody had confirmed is theirs: the account is theirs now,
/// without what others left in it.
async fn proved(svc: &Svc, user: &str) -> Result<User> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let over = if users::claim(&tx, user).await? {
        sessions::end_all(&tx, user).await?
    } else {
        Default::default()
    };
    tx.commit().await?;
    let user = User::by_id(&client, user).await?.ok_or_else(spent)?;
    drop(client);
    svc.ended(over).await?;
    svc.app.events.wake();
    Ok(user)
}
