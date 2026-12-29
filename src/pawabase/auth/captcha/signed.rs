//! Words only this project can have written: puzzles, passes, and what spares someone a check.
//!
//! They are not kept anywhere. What they say can be read by anyone, so nothing secret is in them.

use std::time::Duration;

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use chrono::Utc;
use serde_json::{Value, json};

use super::{risk::short, settings::Captcha};
use crate::auth::service::{Svc, network};
use crate::engine::{
    Ctx,
    crypto::{same, word},
};

/// What a pass starts with.
pub const PASS: &str = "pbc1.";
/// A pass is good for so many seconds, which leaves time to fill in the rest of a form.
const PASS_SECONDS: i64 = 300;
/// So many requests one solved check covers.
const CLEARED: u32 = 25;

/// Writes `said` down, with a signature.
pub fn sign(svc: &Svc, purpose: &str, said: &Value) -> String {
    let body = URL_SAFE_NO_PAD.encode(said.to_string());
    let signature = svc.derive(purpose, &body);
    format!("{body}.{signature}")
}

/// What was written down, when it was us and it is not over: `e` is until when.
pub fn read(svc: &Svc, purpose: &str, word: &str) -> Result<Value, &'static str> {
    let (body, signature) = word.split_once('.').ok_or("malformed")?;
    if !same(&svc.derive(purpose, body), signature) {
        return Err("not issued here");
    }
    let said: Value = URL_SAFE_NO_PAD
        .decode(body)
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .ok_or("malformed")?;
    if said["e"].as_i64().is_none_or(|until| until < Utc::now().timestamp()) {
        return Err("expired");
    }
    Ok(said)
}

/// What someone gets who solved a check: their next requests are not asked.
pub fn clearance(svc: &Svc, conf: &Captcha, ctx: &Ctx) -> Option<String> {
    let until = Utc::now().timestamp() + conf.clearance_minutes * 60;
    (conf.clearance_minutes > 0).then(|| {
        let agent = short(ctx.agent.as_deref().unwrap_or_default());
        sign(svc, "captcha clearance", &json!({"i": word(9), "u": agent, "e": until}))
    })
}

/// Whether a clearance is good for one more request of this browser.
pub fn is_cleared(svc: &Svc, conf: &Captcha, ctx: &Ctx, clearance: Option<&str>) -> bool {
    let Some(said) = clearance
        .filter(|clearance| conf.clearance_minutes > 0 && clearance.len() <= 512)
        .and_then(|clearance| read(svc, "captcha clearance", clearance).ok())
    else {
        return false;
    };
    let keep = Duration::from_secs(conf.clearance_minutes as u64 * 60);
    said["u"] == short(ctx.agent.as_deref().unwrap_or_default())
        && svc.captcha.memory.add(&format!("clear:{}", said["i"]), keep) <= CLEARED
}

/// A pass for one action, good once, and until when.
pub fn pass(
    svc: &Svc,
    ctx: &Ctx,
    action: &str,
    site: Option<&str>,
    risk: u32,
    provider: &str,
    unverified: bool,
) -> (String, i64) {
    let now = Utc::now().timestamp();
    let said = json!({
        "i": word(12),
        "a": action,
        "h": site,
        "t": now,
        "e": now + PASS_SECONDS,
        "r": risk,
        "p": provider,
        "u": unverified,
        // whose it was, to compare with later; not the address itself
        "ip": short(&network(&ctx.ip)),
    });
    (format!("{PASS}{}", sign(svc, "captcha pass", &said)), now + PASS_SECONDS)
}

/// Checks a pass and uses it up. One for another action is refused, and stays good for that one.
pub fn take_pass(svc: &Svc, pass: &str, action: Option<&str>) -> Result<Value, &'static str> {
    let word = pass.strip_prefix(PASS).filter(|_| pass.len() <= 2048).ok_or("malformed")?;
    let said = read(svc, "captcha pass", word)?;
    if action.is_some_and(|action| said["a"] != action) {
        return Err("solved for another action");
    }
    let keep = Duration::from_secs(PASS_SECONDS as u64 + 60);
    if !svc.captcha.memory.first(&format!("pass:{}", said["i"]), keep) {
        return Err("already used");
    }
    Ok(said)
}
