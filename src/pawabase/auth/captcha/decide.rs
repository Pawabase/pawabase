//! Whether one request may go on, has to solve a check first, or is refused.

use std::time::Duration;

use ax1s_http::Status;
use serde_json::{Value, json};

use super::{
    provider::{self, No},
    puzzle,
    risk::{self, Risk},
    settings::{Captcha, FailMode, Mode, Provider},
    signed,
};
use crate::auth::{
    history::{self, Entry},
    service::{Svc, network},
};
use crate::engine::{Ctx, Error, Result};

/// What is asked for, and what it brings.
pub struct Asked<'a> {
    pub ctx: &'a Ctx,
    pub action: &'a str,
    /// The email or name it is about.
    pub account: Option<&'a str>,
    /// What was solved.
    pub token: Option<&'a str>,
}

/// Why a request does not go on.
pub enum Refusal {
    /// It has to solve this first.
    Needed(Value),
    /// What it solved was wrong, and why; here is another.
    Failed(&'static str, Value),
    /// Its address did too much, and may come back after so many seconds.
    Blocked(String, u64),
    /// The provider is away, and the admin wants nobody through without it.
    Away(&'static str),
}

/// What was solved is good. `unverified`: only because the provider is away.
pub struct Good {
    pub provider: &'static str,
    pub unverified: bool,
}

/// What went on, and what it earned.
pub enum Passed {
    /// Nobody guards this, so nothing is learned from it either.
    Unguarded,
    /// With a clearance, when a check was just solved.
    Through(Option<String>),
}

impl From<Refusal> for Error {
    fn from(refusal: Refusal) -> Self {
        let new = |status, code, message| Self::new(status, code, message);
        match refusal {
            Refusal::Needed(check) => new(
                Status::FORBIDDEN,
                "captcha_required",
                "Complete the security check to continue.",
            )
            .details(json!({"captcha": check})),
            Refusal::Failed(why, check) => new(
                Status::FORBIDDEN,
                "captcha_failed",
                "The security check did not pass. Try it again.",
            )
            .details(json!({"captcha": check, "reason": why})),
            Refusal::Blocked(_, seconds) => {
                Self::too_many("Too many attempts from this address. Try again later.", seconds)
                    .code("too_many_attempts")
            }
            Refusal::Away(_) => Self {
                retry_after: Some(60),
                ..new(
                    Status::SERVICE_UNAVAILABLE,
                    "captcha_unavailable",
                    "The security check is not available right now. Try again in a minute.",
                )
            },
        }
    }
}

/// Whether the provider is away, for an admin who chose what happens then.
pub fn away(svc: &Svc, conf: &Captcha) -> Option<FailMode> {
    (!conf.own() && provider::is_away(svc)).then_some(conf.fail_mode)
}

/// What to solve: our puzzle, or the provider's own.
pub fn check_for(svc: &Svc, conf: &Captcha, action: &str, risk: &Risk, ours: bool) -> Value {
    if conf.own() || ours {
        return puzzle::new(svc, action, puzzle::bits(conf, action, risk));
    }
    let mut check = json!({
        "provider": conf.provider,
        "site_key": conf.site_key,
        "action": action,
        "provider_action": conf.provider.action(action),
    });
    if conf.provider == Provider::Recaptcha {
        check["recaptcha_version"] = json!(conf.recaptcha_version);
    }
    check
}

/// How risky it is. An address that did too much is blocked for a while.
pub fn judged(svc: &Svc, conf: &Captcha, asked: &Asked<'_>) -> Result<Risk, Refusal> {
    let memory = &svc.captcha.memory;
    let block = format!("block:{}", network(&asked.ctx.ip));
    if let Some(left) = memory.left(&block) {
        memory.outcome(asked.action, "blocked");
        return Err(Refusal::Blocked("this address is blocked".into(), left.as_secs().max(1)));
    }
    let risk = risk::judge(memory, asked.ctx, asked.action, asked.account);
    if risk.score < conf.block_score {
        return Ok(risk);
    }
    let seconds = conf.block_minutes * 60;
    memory.add(&block, Duration::from_secs(seconds));
    memory.outcome(asked.action, "blocked");
    Err(Refusal::Blocked(risk.reasons.join("; "), seconds))
}

/// Looks at what was solved.
pub async fn solved(
    svc: &Svc,
    conf: &Captcha,
    asked: &Asked<'_>,
    risk: &Risk,
) -> Result<Result<Good, Refusal>> {
    let (memory, action, token) =
        (&svc.captcha.memory, asked.action, asked.token.unwrap_or_default());
    let address = network(&asked.ctx.ip);
    let away = away(svc, conf);
    let ours = conf.own() || away == Some(FailMode::Fallback);
    let checked = if token.starts_with(puzzle::ANSWER) {
        // in place of the provider's only while that one is away
        let least = conf.difficulty.min(puzzle::bits(conf, action, risk));
        match ours {
            true => puzzle::check(svc, action, token, least).map(|()| "pawabase"),
            false => Err("not accepted while the provider is reachable"),
        }
        .map_err(No::Wrong)
    } else if token.starts_with(signed::PASS) {
        // the widget checked this browser already
        signed::take_pass(svc, token, Some(action)).map(|_| "pawabase").map_err(No::Wrong)
    } else if conf.own() {
        Err(No::Wrong("malformed"))
    } else if away == Some(FailMode::Closed) {
        Err(No::Away("the provider is unreachable"))
    } else {
        provider::check(svc, conf, asked.ctx, action, token).await?.map(|()| conf.provider.name())
    };
    Ok(match checked {
        Ok(provider) => {
            memory.forget(&format!("ask:{address}"));
            memory.outcome(action, "passed");
            Ok(Good { provider, unverified: false })
        }
        Err(No::Wrong(why)) => {
            let window = Duration::from_secs(conf.window_minutes * 60);
            memory.add(&format!("bad:{address}"), window);
            memory.outcome(action, "failed");
            Err(Refusal::Failed(why, check_for(svc, conf, action, risk, ours)))
        }
        Err(No::Away(why)) => match conf.fail_mode {
            FailMode::Open => {
                memory.outcome(action, "unverified");
                Ok(Good { provider: "none", unverified: true })
            }
            FailMode::Closed => Err(Refusal::Away(why)),
            FailMode::Fallback => {
                // our own puzzle is taken from now on, also when this was the first failure
                memory.add("away", Duration::from_secs(60));
                memory.outcome(action, "challenged");
                Err(Refusal::Needed(check_for(svc, conf, action, risk, true)))
            }
        },
    })
}

/// Whether a request to sign in may go on.
pub async fn decide(
    svc: &Svc,
    conf: &Captcha,
    asked: &Asked<'_>,
    clearance: Option<&str>,
) -> Result<Result<Passed, Refusal>> {
    let (ctx, action, memory) = (asked.ctx, asked.action, &svc.captcha.memory);
    let mode = conf.mode_of(action);
    // a server with a secret key speaks for many people
    if mode == Mode::Off || ctx.credential.is_service() || conf.trusts(&ctx.ip) {
        return Ok(Ok(Passed::Unguarded));
    }
    let risk = match judged(svc, conf, asked) {
        Ok(risk) => risk,
        Err(refusal) => return Ok(Err(refusal)),
    };
    if mode == Mode::Adaptive && risk.score < conf.challenge_score {
        return Ok(Ok(Passed::Through(None)));
    }
    let away = away(svc, conf);
    if away == Some(FailMode::Open) {
        memory.outcome(action, "unverified");
        return Ok(Ok(Passed::Through(None)));
    }
    if asked.token.is_none() {
        if signed::is_cleared(svc, conf, ctx, clearance) {
            memory.outcome(action, "cleared");
            return Ok(Ok(Passed::Through(None)));
        }
        if away == Some(FailMode::Closed) {
            return Ok(Err(Refusal::Away("the provider is unreachable")));
        }
        let window = Duration::from_secs(conf.window_minutes * 60);
        memory.add(&format!("ask:{}", network(&ctx.ip)), window);
        memory.outcome(action, "challenged");
        let check = check_for(svc, conf, action, &risk, away.is_some());
        return Ok(Err(Refusal::Needed(check)));
    }
    Ok(solved(svc, conf, asked, &risk).await?.map(|good| {
        Passed::Through((!good.unverified).then(|| signed::clearance(svc, conf, ctx)).flatten())
    }))
}

/// Writes a refusal into the history, once a minute for each address, so that an attack cannot
/// fill it. Being asked for a check is no refusal.
pub async fn note(svc: &Svc, asked: &Asked<'_>, refusal: &Refusal) -> Result<()> {
    let (kind, why) = match refusal {
        Refusal::Needed(_) => return Ok(()),
        Refusal::Failed(why, _) => ("failed", *why),
        Refusal::Blocked(why, _) => ("blocked", why.as_str()),
        Refusal::Away(why) => ("unavailable", *why),
    };
    let word = format!("noted:{kind}:{}:{}", asked.action, network(&asked.ctx.ip));
    if !svc.captcha.memory.first(&word, Duration::from_secs(60)) {
        return Ok(());
    }
    let reason: String = format!("{kind}: {why}").chars().take(255).collect();
    let entry = Entry {
        kind: "captcha",
        method: asked.action,
        user: None,
        email: asked.account.filter(|account| account.len() <= 254),
        reason: Some(&reason),
    };
    history::note(&svc.app.db, asked.ctx, false, entry).await
}
