//! Asking Cloudflare Turnstile, hCaptcha or Google reCAPTCHA whether a check was solved.

use std::time::Duration;

use chrono::{DateTime, Utc};
use serde_json::{Value, json};

use super::settings::{Captcha, Provider, Version};
use crate::auth::service::Svc;
use crate::engine::{Ctx, Result};

/// A solved check is good for so many seconds, whatever the provider says.
const GOOD_FOR: i64 = 300;
/// So many failures to reach it in a minute, and it is not asked for the next one.
const OUTAGES: u32 = 3;
const MINUTE: Duration = Duration::from_secs(60);
const HOUR: Duration = Duration::from_secs(3600);
/// What providers say when our keys are wrong, and not the visitor.
const WRONG_KEYS: [&str; 5] = [
    "invalid-input-secret",
    "missing-input-secret",
    "sitekey-secret-mismatch",
    "invalid-keys",
    "secret-key-invalid",
];
const USED: [&str; 3] = ["timeout-or-duplicate", "expired-input-response", "already-seen-response"];

/// Why a check does not count.
pub enum No {
    /// It is the visitor's: not solved, too old, or for something else.
    Wrong(&'static str),
    /// It is not: the provider is away, or our keys are wrong.
    Away(&'static str),
}

impl Provider {
    pub fn name(self) -> &'static str {
        match self {
            Self::Pawabase => "pawabase",
            Self::Turnstile => "turnstile",
            Self::Hcaptcha => "hcaptcha",
            Self::Recaptcha => "recaptcha",
        }
    }

    fn url(self) -> &'static str {
        match self {
            Self::Hcaptcha => "https://api.hcaptcha.com/siteverify",
            Self::Recaptcha => "https://www.google.com/recaptcha/api/siteverify",
            _ => "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        }
    }

    /// An action as it may be called there: Google knows no `-`.
    pub fn action(self, action: &str) -> String {
        if self == Self::Recaptcha { action.replace('-', "_") } else { action.to_owned() }
    }
}

/// Whether the provider failed several times a moment ago.
pub fn is_away(svc: &Svc) -> bool {
    svc.captcha.memory.count("away") > 0
}

/// How the provider is, for an admin.
pub fn health(svc: &Svc, conf: &Captcha) -> Value {
    json!({
        "provider": conf.provider,
        "reachable": conf.own() || !is_away(svc),
        "keys_rejected": !conf.own() && svc.captcha.memory.count("wrong keys") > 0,
        "counting": "this process",
    })
}

/// Asks twice at most. No answer that can be read counts as none.
async fn ask(svc: &Svc, conf: &Captcha, token: &str, ip: Option<&str>) -> Result<Option<Value>> {
    let secret = conf.secret(svc)?;
    let mut form = vec![("secret", secret.as_str()), ("response", token)];
    form.extend(ip.map(|ip| ("remoteip", ip)));
    if conf.provider == Provider::Hcaptcha {
        form.push(("sitekey", &conf.site_key));
    }
    let url = svc.captcha.instead.as_deref().unwrap_or(conf.provider.url());
    for _ in 0..2 {
        let answer = svc.captcha.http.post(url).form(&form).send().await;
        if let Ok(answer) = answer.and_then(|answer| {
            if answer.status().is_server_error() { answer.error_for_status() } else { Ok(answer) }
        }) && let Ok(said) = answer.json::<Value>().await
            && said.is_object()
        {
            return Ok(Some(said));
        }
    }
    Ok(None)
}

fn codes(said: &Value) -> Vec<&str> {
    said["error-codes"].as_array().into_iter().flatten().filter_map(Value::as_str).collect()
}

/// Asks about one check, and looks at what the provider leaves to us: the site, the action, its
/// age and the score. A token is good once.
pub async fn check(
    svc: &Svc,
    conf: &Captcha,
    ctx: &Ctx,
    action: &str,
    token: &str,
) -> Result<std::result::Result<(), No>> {
    let memory = &svc.captcha.memory;
    if token.len() > 4096 {
        return Ok(Err(No::Wrong("malformed")));
    }
    let spent = format!("spent:{}", crate::engine::crypto::sha256(token));
    if !memory.first(&spent, Duration::from_secs(GOOD_FOR as u64 + 30)) {
        return Ok(Err(No::Wrong("already used or expired")));
    }
    let said = ask(svc, conf, token, Some(&ctx.ip)).await?;
    let judged = judge(conf, action, said.as_ref());
    if let Err(No::Away(why)) = &judged {
        // nobody looked at it, so it can be sent again
        memory.forget(&spent);
        if said.is_some_and(|said| codes(&said).iter().any(|code| WRONG_KEYS.contains(code))) {
            tracing::error!(provider = conf.provider.name(), "the captcha keys are refused");
            memory.add("wrong keys", HOUR);
        } else if memory.add("outages", MINUTE) >= OUTAGES {
            tracing::warn!(provider = conf.provider.name(), why, "the captcha provider is away");
            memory.add("away", MINUTE);
        }
    }
    Ok(judged)
}

fn judge(conf: &Captcha, action: &str, said: Option<&Value>) -> std::result::Result<(), No> {
    let away = No::Away("the provider is unreachable");
    let Some(said) = said else {
        return Err(away);
    };
    if said["success"] != true {
        let codes = codes(said);
        let any = |known: &[&str]| codes.iter().any(|code| known.contains(code));
        return Err(if any(&WRONG_KEYS) {
            No::Away("the captcha keys are not valid")
        } else if any(&USED) {
            No::Wrong("already used or expired")
        } else if any(&["internal-error", "bad-request"]) && !any(&["invalid-input-response"]) {
            away
        } else {
            No::Wrong("not solved")
        });
    }
    if !conf.allows(said["hostname"].as_str()) {
        return Err(No::Wrong("solved on another site"));
    }
    if said["action"]
        .as_str()
        .is_some_and(|solved| !solved.is_empty() && solved != conf.provider.action(action))
    {
        return Err(No::Wrong("solved for another action"));
    }
    let at = said["challenge_ts"].as_str().and_then(|at| DateTime::parse_from_rfc3339(at).ok());
    if at.is_some_and(|at| Utc::now().timestamp() - at.timestamp() > GOOD_FOR) {
        return Err(No::Wrong("already used or expired"));
    }
    // For Google 1 is a person, for hCaptcha 0 is.
    let person = match (conf.provider, said["score"].as_f64()) {
        (Provider::Recaptcha, score) if conf.recaptcha_version == Version::V3 => score,
        (Provider::Hcaptcha, Some(score)) => Some(1.0 - score),
        _ => None,
    };
    if person.is_some_and(|person| person < conf.min_score) {
        return Err(No::Wrong("scored as automated"));
    }
    Ok(())
}

/// Whether the provider takes our secret. It is asked about a token that cannot be right: when it
/// complains about that one, and not about the secret, the secret is good.
pub async fn try_keys(svc: &Svc, conf: &Captcha) -> Result<Value> {
    let answer = |ok: bool, message: &str| {
        Ok(json!({"ok": ok, "provider": conf.provider, "message": message}))
    };
    if conf.own() {
        return answer(true, "Built in: there are no keys to check.");
    }
    if conf.site_key.is_empty() || conf.sealed_key.is_empty() {
        return answer(false, "Add the site key and the secret key first.");
    }
    let Some(said) = ask(svc, conf, "pawabase-key-check", None).await? else {
        return answer(false, "The provider could not be reached. Try again.");
    };
    if codes(&said).iter().any(|code| WRONG_KEYS.contains(code)) {
        return answer(false, "The provider does not accept this secret key.");
    }
    svc.captcha.memory.forget("wrong keys");
    answer(true, "The provider accepts the secret key.")
}
