//! The check for any form of the app: ask what to solve, swap it for a pass, and let the form's
//! own server ask whether the pass is good.

use std::time::Duration;

use chrono::DateTime;
use serde_json::{Value, json};

use super::{
    decide::{Asked, Good, Refusal, away, check_for, judged, note, solved},
    is_form,
    risk::{judge, short},
    settings::{Captcha, FailMode, Mode},
    signed::{pass, take_pass},
};
use crate::auth::service::{Svc, network};
use crate::engine::{Ctx, Result};

/// What a page should solve before an action, and whether it has to now.
///
/// A form always ends in a pass, also while protection is off: whoever put the check on a form
/// wants one. What differs is how much work it is.
pub fn prepare(svc: &Svc, conf: &Captcha, ctx: &Ctx, action: &str, account: Option<&str>) -> Value {
    let memory = &svc.captcha.memory;
    let away = away(svc, conf);
    let ours = away == Some(FailMode::Fallback);
    if !is_form(action) {
        let mode = conf.mode_of(action);
        if mode == Mode::Off || conf.trusts(&ctx.ip) {
            return json!({"required": false, "mode": "off", "captcha": null});
        }
        let risk = judge(memory, ctx, action, account);
        return json!({
            "required": mode == Mode::Always || risk.score >= conf.challenge_score,
            "mode": mode,
            "captcha": check_for(svc, conf, action, &risk, ours),
        });
    }
    let nothing = json!({"provider": "none", "action": action});
    if conf.trusts(&ctx.ip) {
        return json!({"required": false, "mode": "trusted", "captcha": nothing});
    }
    let mode = if conf.mode == Mode::Adaptive { Mode::Adaptive } else { Mode::Always };
    match away {
        Some(FailMode::Open) => {
            json!({"required": false, "mode": "unverified", "captcha": nothing})
        }
        Some(FailMode::Closed) => {
            json!({"required": true, "mode": mode, "captcha": null, "unavailable": true})
        }
        _ => {
            let risk = judge(memory, ctx, action, None);
            let window = Duration::from_secs(conf.window_minutes * 60);
            memory.add(&format!("ask:{}", network(&ctx.ip)), window);
            let check = check_for(svc, conf, action, &risk, ours);
            json!({"required": true, "mode": mode, "captcha": check})
        }
    }
}

/// Swaps what was solved for a pass. `site` is where the page is.
pub async fn redeem(
    svc: &Svc,
    conf: &Captcha,
    asked: &Asked<'_>,
    site: Option<&str>,
) -> Result<Value> {
    match earned(svc, conf, asked, site).await? {
        Ok(pass) => Ok(pass),
        Err(refusal) => {
            note(svc, asked, &refusal).await?;
            Err(refusal.into())
        }
    }
}

async fn earned(
    svc: &Svc,
    conf: &Captcha,
    asked: &Asked<'_>,
    site: Option<&str>,
) -> Result<Result<Value, Refusal>> {
    let (ctx, action, memory) = (asked.ctx, asked.action, &svc.captcha.memory);
    let window = Duration::from_secs(conf.window_minutes * 60);
    let risk = match judged(svc, conf, asked) {
        Ok(risk) => risk,
        Err(refusal) => return Ok(Err(refusal)),
    };
    let away = away(svc, conf);
    let ours = away == Some(FailMode::Fallback);
    let good = if site.is_some() && !conf.allows(site) {
        memory.add(&format!("bad:{}", network(&ctx.ip)), window);
        memory.outcome(action, "failed");
        let check = check_for(svc, conf, action, &risk, ours);
        Err(Refusal::Failed("not one of your sites", check))
    } else if conf.trusts(&ctx.ip) {
        memory.outcome(action, "passed");
        Ok(Good { provider: "trusted", unverified: false })
    } else if asked.token.is_some() {
        solved(svc, conf, asked, &risk).await?
    } else {
        match away {
            Some(FailMode::Open) => {
                memory.outcome(action, "unverified");
                Ok(Good { provider: "none", unverified: true })
            }
            Some(FailMode::Closed) => Err(Refusal::Away("the provider is unreachable")),
            _ => {
                memory.outcome(action, "challenged");
                Err(Refusal::Needed(check_for(svc, conf, action, &risk, ours)))
            }
        }
    };
    Ok(good.map(|good| {
        if is_form(action) {
            memory.add(&format!("form:{}", network(&ctx.ip)), window);
        }
        let (pass, until) =
            pass(svc, ctx, action, site, risk.score, good.provider, good.unverified);
        json!({"pass": pass, "action": action, "expires_at": until})
    }))
}

/// Whether a pass that a form got is good, in the words Turnstile and reCAPTCHA answer with, so
/// that code written for them reads it.
///
/// `score` is from 0, certainly a script, to 1. It is lower when the pass comes from another
/// address than the one that earned it.
pub fn site_verify(svc: &Svc, sent: &str, ip: Option<&str>, action: Option<&str>) -> Value {
    if sent.is_empty() {
        return json!({"success": false, "error-codes": ["missing-input-response"]});
    }
    let said = match take_pass(svc, sent, action) {
        Ok(said) => said,
        Err(why) => {
            let code = match why {
                "expired" | "already used" => "timeout-or-duplicate",
                "solved for another action" => "action-mismatch",
                _ => "invalid-input-response",
            };
            return json!({"success": false, "error-codes": [code], "reason": why});
        }
    };
    let same = ip.map(|ip| said["ip"] == short(&network(ip)));
    let elsewhere = if same == Some(false) { 25 } else { 0 };
    let points = 100 - (said["r"].as_i64().unwrap_or(0) + elsewhere).min(100);
    json!({
        "success": true,
        "challenge_ts": said["t"].as_i64().and_then(|at| DateTime::from_timestamp(at, 0)),
        "hostname": said["h"],
        "action": said["a"],
        "provider": said["p"],
        "score": points as f64 / 100.0,
        "unverified": said["u"],
        "same_address": same,
        "error-codes": [],
    })
}
