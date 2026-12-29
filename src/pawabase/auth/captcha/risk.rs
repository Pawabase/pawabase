//! How much a request looks like an attack, from what its address and its account did before.

use std::time::Duration;

use super::{is_form, memory::Memory, settings::Captcha};
use crate::auth::service::network;
use crate::engine::{Ctx, crypto::sha256};

/// The actions that send a mail.
const MAILING: [&str; 4] = ["magic_link", "email_code", "recover", "verify_resend"];
/// So many different accounts of one address are told apart.
const MOST_ACCOUNTS: u32 = 1000;
/// Programs that say what they are. Not an attack by itself, only one sign of several.
const SCRIPTS: [&str; 13] = [
    "curl/",
    "wget/",
    "python-requests",
    "python-httpx",
    "aiohttp",
    "go-http-client",
    "java/",
    "libwww",
    "scrapy",
    "headlesschrome",
    "phantomjs",
    "node-fetch",
    "axios/",
];

/// From 0, which is nothing unusual, to 100, and why.
#[derive(Debug, Default)]
pub struct Risk {
    pub score: u32,
    pub reasons: Vec<String>,
}

impl Risk {
    /// `count` things add `each` once there are more than `free`, and `most` at most.
    fn add(&mut self, count: u32, free: u32, each: u32, most: u32, what: &str) {
        let points = count.saturating_sub(free).saturating_mul(each).min(most);
        if points > 0 {
            self.score = (self.score + points).min(100);
            self.reasons.push(format!("{count} {what}"));
        }
    }
}

/// Judges a request. `account` is the email or name it is about.
pub fn judge(memory: &Memory, ctx: &Ctx, action: &str, account: Option<&str>) -> Risk {
    let address = network(&ctx.ip);
    let of = |what: &str| memory.count(&format!("{what}:{address}"));
    let mut risk = Risk::default();
    risk.add(of("fail"), 2, 9, 45, "failed attempts from this address");
    risk.add(of("accounts"), 3, 8, 40, "different accounts tried from this address");
    if let Some(account) = account {
        risk.add(memory.count(&aimed_at(account)), 4, 5, 35, "failed attempts on this account");
    }
    if matches!(action, "signup" | "anonymous") {
        risk.add(of("made"), 2, 14, 40, "accounts created from this address");
    }
    risk.add(of("bad"), 1, 10, 30, "failed checks from this address");
    // a person solves the check they see; what asks again and again does not read the answer
    risk.add(of("ask"), 3, 4, 30, "checks left unsolved by this address");
    if MAILING.contains(&action) {
        risk.add(of("mail"), 3, 8, 30, "emails requested from this address");
    }
    if is_form(action) {
        risk.add(of("form"), 8, 4, 40, "forms submitted from this address");
    }
    let agent = ctx.agent.as_deref().unwrap_or_default().to_ascii_lowercase();
    let (points, sign) = if agent.is_empty() {
        (15, "no user agent")
    } else if SCRIPTS.iter().any(|name| agent.contains(name)) {
        (12, "a scripted client")
    } else {
        return risk;
    };
    risk.score = (risk.score + points).min(100);
    risk.reasons.push(sign.into());
    risk
}

/// Remembers how a request ended, for the next one.
pub fn learn(
    memory: &Memory,
    conf: &Captcha,
    ctx: &Ctx,
    action: &str,
    account: Option<&str>,
    status: u16,
) {
    let window = Duration::from_secs(conf.window_minutes * 60);
    let address = network(&ctx.ip);
    let add = |what: &str, keep: Duration| memory.add(&format!("{what}:{address}"), keep);
    if let Some(account) = account
        && action != "signup"
        && memory.count(&format!("accounts:{address}")) < MOST_ACCOUNTS
        && memory.first(&format!("account:{address}:{}", short(account)), window)
    {
        add("accounts", window);
    }
    if MAILING.contains(&action) && status < 400 {
        add("mail", window);
    }
    if matches!(action, "signup" | "anonymous") && status < 300 {
        // making many accounts is done slowly, so it is remembered for longer
        add("made", window * 6);
    }
    // a 429 is our own limit, and no guess
    if matches!(action, "signin" | "signup") && matches!(status, 400 | 401 | 403 | 409 | 422) {
        add("fail", window);
        if let Some(account) = account.filter(|_| action == "signin") {
            memory.add(&aimed_at(account), window);
        }
    }
}

fn aimed_at(account: &str) -> String {
    format!("aimed:{}", short(account))
}

/// A word for an account or a browser that does not say which.
pub fn short(text: &str) -> String {
    sha256(&text.trim().to_lowercase())[..20].to_owned()
}
