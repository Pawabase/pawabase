//! Our own check: a sum a browser solves by trying, which costs one visitor nothing and a flood a
//! lot. Find a number so that the SHA-256 of `salt:number` starts with enough zero bits.

use std::time::Duration;

use chrono::Utc;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::{
    is_form,
    risk::Risk,
    settings::{Captcha, Mode},
    signed::{read, sign},
};
use crate::auth::service::Svc;
use crate::engine::crypto::word;

/// What an answer starts with.
pub const ANSWER: &str = "pow1.";
const SECONDS: i64 = 300;
/// About a millisecond of work.
pub const EASIEST: u32 = 10;
const HARDEST: u32 = 26;
/// The riskiest request gets so much on top.
const FOR_RISK: u32 = 6;

/// How hard it should be. A form in the mode for attacks asks for next to nothing until its
/// visitor looks like one.
pub fn bits(conf: &Captcha, action: &str, risk: &Risk) -> u32 {
    let above = risk.score.saturating_sub(conf.challenge_score);
    if is_form(action) && conf.mode == Mode::Adaptive && risk.score < conf.challenge_score {
        return EASIEST;
    }
    let more = above * FOR_RISK / (100 - conf.challenge_score.min(99));
    (conf.difficulty + more).clamp(EASIEST, HARDEST)
}

/// A new one. It is signed, so nothing about it has to be kept.
pub fn new(svc: &Svc, action: &str, bits: u32) -> Value {
    let (salt, until) = (word(16), Utc::now().timestamp() + SECONDS);
    let said = json!({"s": salt, "b": bits, "e": until, "a": action});
    json!({
        "provider": "pawabase",
        "action": action,
        "algorithm": "sha256",
        "challenge": sign(svc, "captcha puzzle", &said),
        "salt": salt,
        "bits": bits,
        "expires_at": until,
    })
}

/// Whether an answer is right, for this action, hard enough, and not used before.
pub fn check(svc: &Svc, action: &str, answer: &str, least: u32) -> Result<(), &'static str> {
    let (challenge, number) = answer
        .strip_prefix(ANSWER)
        .filter(|_| answer.len() <= 1024)
        .and_then(|rest| rest.rsplit_once('.'))
        .ok_or("malformed")?;
    let said = read(svc, "captcha puzzle", challenge)?;
    let bits = said["b"].as_u64().unwrap_or(0) as u32;
    let salt = said["s"].as_str().unwrap_or_default();
    if said["a"] != action {
        return Err("solved for another action");
    }
    if bits < least {
        return Err("too easy for this request");
    }
    if number.is_empty() || number.len() > 20 || !number.bytes().all(|b| b.is_ascii_digit()) {
        return Err("malformed");
    }
    if zeros(&Sha256::digest(format!("{salt}:{number}"))) < bits {
        return Err("wrong answer");
    }
    let keep = Duration::from_secs(SECONDS as u64 + 30);
    if !svc.captcha.memory.first(&format!("spent:{salt}"), keep) {
        return Err("already used");
    }
    Ok(())
}

fn zeros(hash: &[u8]) -> u32 {
    let whole = hash.iter().take_while(|byte| **byte == 0).count();
    whole as u32 * 8 + hash.get(whole).map_or(0, |byte| byte.leading_zeros())
}
