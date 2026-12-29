//! Answering the second step.

use ax1s_db::{Executor, Record, sql};
use std::time::Duration;

use crate::engine::{Ctx, Error, Result};
use serde_json::{Value, json};

use super::recovery::recovery_hash;
use crate::auth::{
    codes::{self, spent, wrong_code},
    devices,
    history::{self, Entry},
    service::Svc,
    sessions::Proof,
    users::User,
};

impl Svc {
    /// So many tries at one person's second step, however many sign-ins they are spread over.
    pub fn mfa_tries(&self, user: &str) -> Result<()> {
        self.most("mfa", user, 10, Duration::from_secs(900))?;
        self.most("mfa-day", user, 50, Duration::from_secs(86_400))
    }

    /// Forgets the tries, after a right answer.
    pub fn mfa_good(&self, user: &str) {
        self.forgive("mfa", user);
        self.forgive("mfa-day", user);
    }

    /// Which of someone's second steps a code answers, using it up.
    async fn answers(
        &self,
        db: &dyn Executor,
        user: &str,
        code: &str,
    ) -> Result<Option<&'static str>> {
        let code = code.trim().replace(' ', "");
        if code.len() == 6 && code.bytes().all(|b| b.is_ascii_digit()) {
            for row in db
                .all::<Record>(sql!(
                    "SELECT id, kind, sealed FROM auth.mfa_factors \
                        WHERE user_id = {user} AND confirmed_at IS NOT NULL \
                        ORDER BY kind DESC"
                ))
                .await?
            {
                let (id, kind): (String, String) = (row.get(0), row.get(1));
                if kind == "totp" {
                    if self.check_totp(db, &id, &row.get::<_, Vec<u8>>(2), &code).await? {
                        return Ok(Some("totp"));
                    }
                } else if self.take_digits(db, codes::MFA_EMAIL, user, &code).await?.is_some() {
                    return Ok(Some("email"));
                }
            }
            return Ok(None);
        }
        let used = db
            .run(sql!(
                "UPDATE auth.recovery_codes SET used_at = now() \
                    WHERE user_id = {user} AND hash = {recovery_hash(user, &code)} \
                    AND used_at IS NULL"
            ))
            .await?;
        Ok((used == 1).then_some("recovery_code"))
    }
}

/// Someone who is signed in answers their second step again, before something that needs it. Gives
/// back which one.
pub async fn prove(
    svc: &Svc,
    ctx: &Ctx,
    db: &dyn Executor,
    user: &User,
    code: &str,
) -> Result<&'static str> {
    if !user.mfa {
        return Err(Error::conflict("This account has no second step.").code("mfa_not_enabled"));
    }
    svc.mfa_tries(&user.id)?;
    let Some(used) = svc.answers(db, &user.id, code).await? else {
        history::note(db, ctx, false, Entry::of("mfa", "account", user).because("wrong code"))
            .await?;
        return Err(wrong_code());
    };
    svc.mfa_good(&user.id);
    Ok(used)
}

/// The end of a sign-in that was asked for a second step.
pub async fn finish(
    svc: &Svc,
    ctx: &Ctx,
    token: &str,
    code: &str,
    org: Option<String>,
    remember: bool,
) -> Result<Value> {
    let db = &svc.app.db;
    let asked = codes::try_at(db, codes::MFA, token).await?;
    let id = asked.user_id.ok_or_else(spent)?;
    svc.mfa_tries(&id)?;
    let user = User::by_id(db, &id).await?.ok_or_else(spent)?;
    let method = asked.data["method"].as_str().unwrap_or("password").to_owned();
    let Some(used) = svc.answers(db, &id, code).await? else {
        history::note(db, ctx, false, Entry::of("mfa", &method, &user).because("wrong code"))
            .await?;
        return Err(wrong_code());
    };
    codes::take(db, codes::MFA, token).await?;
    drop(db);
    svc.mfa_good(&id);
    let org = org.or_else(|| asked.data["org"].as_str().map(str::to_owned));
    let settings = svc.settings().await?;
    let remember = remember && settings.devices.track && settings.devices.remember_days > 0;
    let (ctx, device) = if remember { devices::named(ctx) } else { (ctx.clone(), None) };
    let mut answer = svc
        .sign_in(&ctx, &user, Proof { method: &method, aal: "aal2", org: org.as_deref() })
        .await?;
    answer["mfa_method"] = json!(used);
    if remember {
        svc.trust(&ctx, &settings, &user).await?;
        answer["device_remembered"] = json!(true);
        // to be sent as `x-device-id` from now on
        if let Some(device) = device {
            answer["device_id"] = json!(device);
        }
    }
    Ok(answer)
}

/// Whose sign-in waits for a second step to be set up. Someone who has one by now cannot go round
/// it this way.
pub async fn waiting(db: &dyn Executor, token: &str) -> Result<(User, Value)> {
    let code = codes::look(db, codes::MFA_SETUP, token).await?;
    let user = User::by_id(db, &code.user_id.ok_or_else(spent)?)
        .await?
        .filter(|u| !u.mfa && u.blocked_at.is_none())
        .ok_or_else(spent)?;
    Ok((user, code.data))
}
