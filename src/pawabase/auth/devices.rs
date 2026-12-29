//! Where people sign in from: which browsers and apps are theirs, which one is new, and which may
//! skip the second step for a while.
//!
//! A device is known by a word it keeps and sends (the `x-device-id` header or the `pb_device`
//! cookie). One that sends none is still written down, by what its browser calls itself, but never
//! trusted: anyone can call themselves the same.

use ax1s_db::{Executor, Record, Sql, sql};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

use crate::auth::{config::Settings, service::Svc, users::User};
use crate::engine::{
    Ctx, Error, Result,
    crypto::{sha256, word},
};

/// What a device is known by, as it is kept.
fn key_of(ctx: &Ctx) -> String {
    match &ctx.device {
        Some(device) => sha256(device),
        None => format!("agent:{}", sha256(ctx.agent.as_deref().unwrap_or_default())),
    }
}

/// What to call a browser or an app: "Chrome on macOS".
fn label(agent: &str) -> String {
    let find = |names: &[(&str, &'static str)]| {
        names.iter().find(|(sign, _)| agent.contains(sign)).map(|(_, name)| *name)
    };
    let browser = find(&[
        ("Edg/", "Edge"),
        ("OPR/", "Opera"),
        ("Firefox/", "Firefox"),
        ("Chrome/", "Chrome"),
        ("Safari/", "Safari"),
        ("okhttp", "Android app"),
        ("CFNetwork", "Apple app"),
        ("curl/", "curl"),
    ]);
    let system = find(&[
        ("Windows", "Windows"),
        ("Android", "Android"),
        ("iPhone", "iOS"),
        ("iPad", "iPadOS"),
        ("Mac OS X", "macOS"),
        ("Linux", "Linux"),
    ]);
    match (browser, system) {
        (Some(browser), Some(system)) => format!("{browser} on {system}"),
        (Some(one), None) | (None, Some(one)) => one.into(),
        _ => "Unknown device".into(),
    }
}

impl Svc {
    /// Whether this device showed its second step a short while ago and was told to be remembered.
    pub async fn trusts(&self, ctx: &Ctx, settings: &Settings, user: &User) -> Result<bool> {
        if settings.devices.remember_days == 0 || ctx.device.is_none() {
            return Ok(false);
        }
        Ok(self
            .app
            .db
            .value(sql!(
                "SELECT EXISTS (SELECT 1 FROM auth.devices WHERE user_id = {user.id} \
                    AND key = {key_of(ctx)} AND trusted_until > now())"
            ))
            .await?)
    }

    /// Writes down where someone just signed in, and tells them when it is somewhere new.
    pub async fn saw_device(
        &self,
        db: &dyn Executor,
        ctx: &Ctx,
        settings: &Settings,
        user: &User,
    ) -> Result<()> {
        let rules = &settings.devices;
        if !rules.track {
            return Ok(());
        }
        let known_before: bool = db
            .value(sql!("SELECT EXISTS (SELECT 1 FROM auth.devices WHERE user_id = {user.id})"))
            .await?;
        let agent = ctx.agent.as_deref().unwrap_or_default();
        let new: bool = db
            .value(sql!(
                "INSERT INTO auth.devices (id, user_id, key, label, user_agent, first_ip, last_ip) \
                    VALUES ({crate::engine::id()}, {user.id}, {key_of(ctx)}, {label(agent)}, \
                    {ctx.agent}, {ctx.ip}, {ctx.ip}) ON CONFLICT (user_id, key) DO UPDATE \
                    SET last_seen_at = now(), last_ip = excluded.last_ip, \
                    sign_ins = auth.devices.sign_ins + 1 RETURNING sign_ins = 1"
            ))
            .await?;
        if rules.max_per_user > 0 {
            db.run(sql!(
                "DELETE FROM auth.devices WHERE id IN (SELECT id FROM auth.devices \
                    WHERE user_id = {user.id} ORDER BY last_seen_at DESC, id DESC \
                    OFFSET {rules.max_per_user})"
            ))
            .await?;
        }
        if new
            && known_before
            && rules.notify_new
            && let Some(email) = &user.email
        {
            let device = format!("{} ({})", label(agent), ctx.ip);
            self.queue_mail(db, "new_device", email, json!({"device": device})).await?;
        }
        Ok(())
    }

    /// Remembers the device someone just signed in from, once it showed its second step.
    pub async fn trust(&self, ctx: &Ctx, settings: &Settings, user: &User) -> Result<()> {
        let days = settings.devices.remember_days as i32;
        self.app
            .db
            .run(sql!(
                "UPDATE auth.devices SET trusted_until = now() + make_interval(days => {days}) \
                    WHERE user_id = {user.id} AND key = {key_of(ctx)}"
            ))
            .await?;
        Ok(())
    }
}

/// The same request from a device that has a word of its own: a new one when it sent none, which
/// is given back so that it can keep it.
pub fn named(ctx: &Ctx) -> (Ctx, Option<String>) {
    if ctx.device.is_some() {
        return (ctx.clone(), None);
    }
    let device = word(24);
    (Ctx { device: Some(device.clone()), ..ctx.clone() }, Some(device))
}

/// The devices a condition holds for, the last seen first. `which` is SQL of ours over `d`, with
/// one value.
pub async fn list(
    db: &dyn Executor,
    which: &str,
    value: &str,
    most: i64,
    ctx: Option<&Ctx>,
) -> Result<Vec<Value>> {
    let current = ctx.map(key_of);
    Ok(db
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT d.id, d.key, d.label, d.user_agent, d.first_ip, d.last_ip, d.sign_ins, \
                    d.created_at, d.last_seen_at, d.trusted_until, u.id, u.email \
                    FROM auth.devices d JOIN auth.users u ON u.id = d.user_id \
                    WHERE {which} ORDER BY d.last_seen_at DESC, d.id DESC LIMIT $2"
            ),
            &[&value, &most],
        ))
        .await?
        .iter()
        .map(|row| {
            let until: Option<DateTime<Utc>> = row.get(9);
            let until = until.filter(|until| *until > Utc::now());
            json!({
                "id": row.get::<_, String>(0),
                "current": current.as_deref() == Some(row.get::<_, String>(1).as_str()),
                "label": row.get::<_, String>(2),
                "user_agent": row.get::<_, Option<String>>(3),
                "first_ip": row.get::<_, Option<String>>(4),
                "last_ip": row.get::<_, Option<String>>(5),
                "sign_ins": row.get::<_, i32>(6),
                "first_seen_at": row.get::<_, DateTime<Utc>>(7),
                "last_seen_at": row.get::<_, DateTime<Utc>>(8),
                "trusted": until.is_some(),
                "trusted_until": until,
                "user_id": row.get::<_, String>(10),
                "user_email": row.get::<_, Option<String>>(11),
            })
        })
        .collect())
}

/// Forgets one of someone's devices. It is asked for the second step again.
pub async fn forget(db: &dyn Executor, user: &str, device: &str) -> Result<()> {
    if db.run(sql!("DELETE FROM auth.devices WHERE id = {device} AND user_id = {user}")).await? == 0
    {
        return Err(Error::not_found("There is no such device."));
    }
    Ok(())
}
