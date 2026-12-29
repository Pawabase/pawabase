//! What an admin chose about bot protection.

use std::{collections::BTreeMap, net::IpAddr};

use base64::{Engine, engine::general_purpose::STANDARD};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

use super::{ACTIONS, puzzle};
use crate::auth::service::{Svc, unprocessable};
use crate::engine::{Error, Result, net};

/// What stands for a secret in the log of changes.
pub const MASKED: &str = "(changed)";
const PURPOSE: &str = "captcha";

/// When people are checked.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    #[default]
    Off,
    /// Only who looks like an attack.
    Adaptive,
    Always,
}

/// Who checks them.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Provider {
    #[default]
    Pawabase,
    Turnstile,
    Hcaptcha,
    Recaptcha,
}

/// What happens while the provider cannot be reached.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum FailMode {
    /// Everyone gets through.
    Open,
    /// Nobody does.
    Closed,
    /// People are checked with our own puzzle.
    #[default]
    Fallback,
}

/// Google's two kinds: a box to tick, or a score.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Version {
    V2,
    #[default]
    V3,
}

/// Bot protection, as it is kept.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Captcha {
    pub mode: Mode,
    pub provider: Provider,
    pub site_key: String,
    /// The provider's secret, sealed. It is never shown.
    pub sealed_key: String,
    pub recaptcha_version: Version,
    /// The lowest score that passes, from 0 to 1, of a provider that gives one.
    pub min_score: f64,
    /// Ways to sign in that are treated in another way than `mode` says.
    pub actions: BTreeMap<String, Mode>,
    /// The sites a check may be solved on; none for any.
    pub hostnames: Vec<String>,
    pub fail_mode: FailMode,
    /// Addresses that are never checked.
    pub trusted_ips: Vec<String>,
    /// So long a solved check spares someone another; 0 for never.
    pub clearance_minutes: i64,
    /// How much work our puzzle is. One more is twice as much.
    pub difficulty: u32,
    /// The risk, from 0 to 100, from which someone is checked, and from which an address is
    /// blocked. 101 blocks nobody.
    pub challenge_score: u32,
    pub block_score: u32,
    pub block_minutes: u64,
    /// What an address did is counted for so long.
    pub window_minutes: u64,
}

impl Default for Captcha {
    fn default() -> Self {
        Self {
            mode: Mode::Off,
            provider: Provider::Pawabase,
            site_key: String::new(),
            sealed_key: String::new(),
            recaptcha_version: Version::V3,
            min_score: 0.5,
            actions: BTreeMap::new(),
            hostnames: vec![],
            fail_mode: FailMode::Fallback,
            trusted_ips: vec![],
            clearance_minutes: 30,
            difficulty: 16,
            challenge_score: 35,
            block_score: 90,
            block_minutes: 15,
            window_minutes: 10,
        }
    }
}

impl Captcha {
    /// How one way to sign in is guarded.
    pub fn mode_of(&self, action: &str) -> Mode {
        match self.mode {
            Mode::Off => Mode::Off,
            mode => self.actions.get(action).copied().unwrap_or(mode),
        }
    }

    pub fn own(&self) -> bool {
        self.provider == Provider::Pawabase
    }

    pub fn trusts(&self, ip: &str) -> bool {
        net::among(ip, &self.trusted_ips)
    }

    /// Whether a check may be solved on this site.
    pub fn allows(&self, site: Option<&str>) -> bool {
        self.hostnames.is_empty()
            || site.is_some_and(|site| {
                let site = site.to_ascii_lowercase();
                self.hostnames.iter().any(|one| match one.strip_prefix('*') {
                    Some(end) => site.ends_with(end),
                    None => site == *one,
                })
            })
    }

    /// The provider's secret.
    pub fn secret(&self, svc: &Svc) -> Result<String> {
        let sealed = STANDARD.decode(&self.sealed_key).map_err(Error::internal)?;
        let secret = svc.app.seal.open(PURPOSE, &sealed).map_err(Error::internal)?;
        String::from_utf8(secret).map_err(Error::internal)
    }

    /// What a sign-in page has to know.
    pub fn public_view(&self) -> Value {
        let on = self.mode != Mode::Off;
        let modes: Map<String, Value> =
            ACTIONS.iter().map(|(name, _)| ((*name).into(), json!(self.mode_of(name)))).collect();
        json!({
            "enabled": on,
            "provider": on.then_some(self.provider),
            "site_key": (on && !self.own()).then_some(&self.site_key),
            "mode": self.mode,
            "recaptcha_version": (on && self.provider == Provider::Recaptcha)
                .then_some(self.recaptcha_version),
            "actions": modes,
        })
    }

    /// The settings without the secret, for an admin.
    pub fn admin_view(&self) -> Value {
        let mut view = json!(self);
        view["has_secret"] = (!self.sealed_key.is_empty()).into();
        view.as_object_mut().map(|fields| fields.remove("sealed_key"));
        view
    }

    /// Why these cannot be used.
    pub fn problem(&self) -> Option<String> {
        if self.mode != Mode::Off
            && !self.own()
            && (self.site_key.is_empty() || self.sealed_key.is_empty())
        {
            return Some("this provider needs a site_key and a secret_key".into());
        }
        if self.site_key.len() > 512 || self.sealed_key.len() > 2048 {
            return Some("a key is too long".into());
        }
        if let Some(name) = self.actions.keys().find(|name| super::is_form(name)) {
            return Some(format!("\"{name}\" is not a way to sign in that can be guarded"));
        }
        if !(0.0..=1.0).contains(&self.min_score) {
            return Some("min_score is from 0 to 1".into());
        }
        if self.hostnames.len() > 50 || self.trusted_ips.len() > 100 {
            return Some("at most 50 sites and 100 addresses".into());
        }
        if let Some(name) = self.hostnames.iter().find(|name| !is_site(name)) {
            return Some(format!("\"{name}\" is not a site, like example.com or *.example.com"));
        }
        if let Some(range) = self.trusted_ips.iter().find(|range| !is_range(range)) {
            return Some(format!("\"{range}\" is not an address or a range, like 10.0.0.0/8"));
        }
        for (field, value, least, most) in [
            ("clearance_minutes", self.clearance_minutes as u64, 0, 1440),
            ("difficulty", self.difficulty.into(), puzzle::EASIEST.into(), 22),
            ("challenge_score", self.challenge_score.into(), 1, 100),
            ("block_score", self.block_score.into(), 1, 101),
            ("block_minutes", self.block_minutes, 1, 1440),
            ("window_minutes", self.window_minutes, 1, 120),
        ] {
            if !(least..=most).contains(&value) {
                return Some(format!("{field} is from {least} to {most}"));
            }
        }
        (self.block_score <= self.challenge_score)
            .then(|| "block_score is higher than challenge_score".into())
    }
}

fn is_site(name: &str) -> bool {
    let name = name.strip_prefix("*.").unwrap_or(name);
    name.len() <= 253
        && name.split('.').all(|label| {
            !label.is_empty()
                && !label.starts_with('-')
                && !label.ends_with('-')
                && label.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'-'))
        })
}

fn is_range(range: &str) -> bool {
    let (base, size) = match range.split_once('/') {
        Some((base, size)) => (base, Some(size)),
        None => (range, None),
    };
    base.parse::<IpAddr>().is_ok_and(|ip| {
        let most = if ip.is_ipv4() { 32 } else { 128 };
        size.is_none_or(|size| size.parse::<u32>().is_ok_and(|size| size <= most))
    })
}

/// Makes a change that an admin sent into one that can be kept: `secret_key` is sealed, and what
/// was only there to be read is left out. A `secret_key` that is empty removes the one there is.
pub fn seal_secret(svc: &Svc, change: &mut Value) -> Result<()> {
    let Some(change) = change.get_mut("captcha").and_then(Value::as_object_mut) else {
        return Ok(());
    };
    change.remove("sealed_key");
    change.remove("has_secret");
    match change.remove("secret_key") {
        None => {}
        Some(Value::String(secret)) if secret.len() <= 512 => {
            let secret = secret.trim();
            let sealed = if secret.is_empty() {
                String::new()
            } else {
                STANDARD.encode(svc.app.seal.seal(PURPOSE, secret.as_bytes()))
            };
            change.insert("sealed_key".into(), sealed.into());
        }
        Some(Value::Null) => {
            change.insert("sealed_key".into(), "".into());
        }
        Some(_) => {
            return Err(unprocessable("captcha.secret_key: a text of up to 512 characters."));
        }
    }
    Ok(())
}
