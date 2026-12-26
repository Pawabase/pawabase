//! How people may sign in to this project: what an admin chose in `/auth/v1/manage/settings`.

use std::{sync::{Arc, Mutex}, time::{Duration, Instant}};
use deadpool_postgres::GenericClient;
use kernel::{Error, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use url::Url;
use crate::{service::{Svc, unprocessable}, users};

/// Another server's change is seen after this long.
const KEPT: Duration = Duration::from_secs(5);

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Settings {
    /// Said in emails, authenticator apps and passkeys.
    pub project_name: String,
    pub signup_enabled: bool,
    /// Not chosen: when the project can send mail.
    pub email_verification_required: Option<bool>,
    pub methods: Methods,
    pub password_policy: PasswordPolicy,
    pub access_token_seconds: i64,
    /// A session unused for so long ends.
    pub session_days: i64,
    /// A session this old ends, used or not; 0 for never.
    pub session_max_days: i64,
    /// The oldest ends when someone has more.
    pub max_sessions: i64,
    pub lockout: Lockout,
    /// Where people land when a link says nothing else.
    pub site_url: String,
    /// Where else tokens may be sent: an address and everything below it.
    pub redirect_urls: Vec<String>,
    pub default_roles: Vec<String>,
    pub allowed_email_domains: Vec<String>,
    pub blocked_email_domains: Vec<String>,
    /// The domain passkeys belong to; not chosen: the site's.
    pub passkey_domain: String,
    pub mfa: Mfa,
    pub orgs: Orgs,
    pub hooks: HookNames,
}
#[derive(Clone, Debug, Serialize, Deserialize)] #[serde(default, deny_unknown_fields)]
pub struct Methods { pub password: bool, pub magic_link: bool, pub email_code: bool, pub anonymous: bool, pub passkeys: bool }
#[derive(Clone, Debug, Serialize, Deserialize)] #[serde(default, deny_unknown_fields)]
pub struct PasswordPolicy { pub min_length: usize, pub max_length: usize, pub upper: bool, pub lower: bool, pub digit: bool, pub symbol: bool,
    /// So many different characters.
    pub min_unique: usize, /// Not one everybody tries first.
    pub no_common: bool, /// Not with their own name or address in it.
    pub no_personal: bool }
/// So many wrong tries at one account, and it takes none for a while.
#[derive(Clone, Debug, Serialize, Deserialize)] #[serde(default, deny_unknown_fields)]
pub struct Lockout { pub attempts: u32, pub minutes: u64 }
#[derive(Clone, Debug, Serialize, Deserialize)] #[serde(default, deny_unknown_fields)]
pub struct Mfa { pub enabled: bool, /// Codes by email count as a second step.
    pub email: bool, pub required: bool }
#[derive(Clone, Debug, Serialize, Deserialize)] #[serde(default, deny_unknown_fields)]
pub struct Orgs { pub create: bool, pub max_per_user: i64, pub custom_roles: bool, pub max_custom_roles: i64, /// Roles every organization has.
    pub roles: Vec<OrgRole>, /// What the app's own roles can allow.
    pub permissions: Vec<OrgPermission> }
#[derive(Clone, Debug, Default, Serialize, Deserialize)] #[serde(deny_unknown_fields)]
pub struct OrgRole { pub key: String, pub name: String, #[serde(default)] pub description: String, #[serde(default)] pub permissions: Vec<String> }
#[derive(Clone, Debug, Default, Serialize, Deserialize)] #[serde(deny_unknown_fields)]
pub struct OrgPermission { pub key: String, #[serde(default)] pub description: String }
#[derive(Clone, Debug, Default, Serialize, Deserialize)] #[serde(default, deny_unknown_fields)]
pub struct HookNames { pub before_signup: Option<String>, pub before_token: Option<String> }

impl Default for Settings {
    fn default() -> Self {
        Self {
            project_name: "Pawabase".into(), signup_enabled: true, email_verification_required: None, methods: Methods::default(), password_policy: PasswordPolicy::default(), access_token_seconds: 600, session_days: 30,
            session_max_days: 0, max_sessions: 50, lockout: Lockout::default(), site_url: String::new(), redirect_urls: vec![], default_roles: vec![], allowed_email_domains: vec![], blocked_email_domains: vec![],
            passkey_domain: String::new(), mfa: Mfa::default(), orgs: Orgs::default(), hooks: HookNames::default(),
        }
    }
}
impl Default for Methods { fn default() -> Self { Self { password: true, magic_link: true, email_code: false, anonymous: false, passkeys: false } } }
impl Default for PasswordPolicy { fn default() -> Self { Self { min_length: 8, max_length: 128, upper: false, lower: false, digit: false, symbol: false, min_unique: 0, no_common: false, no_personal: false } } }
impl Default for Lockout { fn default() -> Self { Self { attempts: 10, minutes: 15 } } }
impl Default for Mfa { fn default() -> Self { Self { enabled: true, email: false, required: false } } }
impl Default for Orgs { fn default() -> Self { Self { create: true, max_per_user: 20, custom_roles: true, max_custom_roles: 20, roles: vec![], permissions: vec![] } } }

impl Settings {
    fn check(&self) -> Result<()> {
        let wrong = |field: &str, message: &str| Err(unprocessable(format!("{field}: {message}.")));
        if self.project_name.trim().is_empty() || self.project_name.chars().count() > 100 { return wrong("project_name", "1 to 100 characters"); }
        if !(60..=86_400).contains(&self.access_token_seconds) { return wrong("access_token_seconds", "from 60 to 86400"); }
        if !(1..=730).contains(&self.session_days) { return wrong("session_days", "from 1 to 730"); }
        if !(0..=3650).contains(&self.session_max_days) { return wrong("session_max_days", "from 0 to 3650"); }
        if !(1..=1000).contains(&self.max_sessions) { return wrong("max_sessions", "from 1 to 1000"); }
        if !(6..=128).contains(&self.password_policy.min_length) { return wrong("password_policy.min_length", "from 6 to 128"); }
        if !(self.password_policy.min_length.max(16)..=1000).contains(&self.password_policy.max_length) { return wrong("password_policy.max_length", "from 16 to 1000, and no less than the shortest"); }
        if self.password_policy.min_unique > 32 { return wrong("password_policy.min_unique", "from 0 to 32"); }
        if !(3..=100).contains(&self.lockout.attempts) { return wrong("lockout.attempts", "from 3 to 100"); }
        if !(1..=1440).contains(&self.lockout.minutes) { return wrong("lockout.minutes", "from 1 to 1440"); }
        if self.redirect_urls.len() > 100 || self.default_roles.len() > 50 || self.allowed_email_domains.len() > 1000 || self.blocked_email_domains.len() > 10_000 { return wrong("settings", "a list is too long"); }
        for url in self.redirect_urls.iter().chain((!self.site_url.is_empty()).then_some(&self.site_url)) { if target(url).is_none() { return wrong("redirect_urls", &format!("\"{url}\" is not an address people can be sent to")); } }
        if self.passkey_domain.contains(['/', ':', ' ']) { return wrong("passkey_domain", "a domain, like example.com"); }
        crate::org_access::check_settings(&self.orgs)?;
        for name in [&self.hooks.before_signup, &self.hooks.before_token].into_iter().flatten() { if name.is_empty() || name.len() > 100 { return wrong("hooks", "a function's name"); } }
        Ok(())
    }
    pub fn verification_required(&self, svc: &Svc) -> bool { self.email_verification_required.unwrap_or_else(|| svc.app.can_mail()) }

    /// Where someone may be sent with their tokens: only an address an admin named, or below it.
    pub fn redirect(&self, given: Option<&str>) -> Result<Option<String>> {
        let Some(given) = given.filter(|g| !g.is_empty()) else { return Ok((!self.site_url.is_empty()).then(|| self.site_url.clone())) };
        let refused = || Error::invalid("redirect_to is not one of this project's allowed addresses.").code("redirect_not_allowed");
        let wanted = target(given).ok_or_else(refused)?;
        let fits = |base: &Url| {
            let below = base.path().trim_end_matches('/');
            base.scheme() == wanted.scheme() && base.host_str() == wanted.host_str() && base.port_or_known_default() == wanted.port_or_known_default()
                && (wanted.path() == base.path() || wanted.path() == below || wanted.path().strip_prefix(below).is_some_and(|rest| rest.starts_with('/')))
        };
        if std::iter::once(&self.site_url).chain(&self.redirect_urls).filter_map(|u| target(u)).any(|base| fits(&base)) { Ok(Some(wanted.into())) } else { Err(refused()) }
    }
    pub fn email_refused(&self, email: &str) -> Result<()> {
        let domain = email.rsplit('@').next().unwrap_or_default();
        let has = |list: &[String]| list.iter().any(|d| d.trim().trim_start_matches('@').eq_ignore_ascii_case(domain));
        if has(&self.blocked_email_domains) || !self.allowed_email_domains.is_empty() && !has(&self.allowed_email_domains) { return Err(Error::forbidden("Addresses at that domain cannot sign up here.").code("email_domain_not_allowed")); }
        Ok(())
    }
}
/// An address a browser or an app can be sent to, without its fragment.
fn target(url: &str) -> Option<Url> {
    if url.len() > 2000 || url.contains(|c: char| c.is_control() || c == '\\' || c == ' ') { return None; }
    let mut url = Url::parse(url).ok()?;
    if matches!(url.scheme(), "javascript" | "data" | "vbscript" | "file" | "blob" | "about" | "ftp" | "ws" | "wss") || !url.username().is_empty() || url.password().is_some() { return None; }
    // an app's own scheme needs something after it that can be compared
    if url.cannot_be_a_base() { return None; }
    url.set_fragment(None);
    Some(url)
}

#[derive(Default)]
pub struct Config(Mutex<Option<(Instant, Arc<Settings>)>>);
impl Svc {
    pub async fn settings(&self) -> Result<Arc<Settings>> {
        if let Some((read, held)) = &*self.config.0.lock().unwrap_or_else(|e| e.into_inner()) && read.elapsed() < KEPT { return Ok(held.clone()); }
        let row = self.app.db().await?.query_opt("SELECT value FROM auth.settings", &[]).await?;
        let settings = Arc::new(match row { Some(row) => serde_json::from_value(row.get(0)).map_err(Error::internal)?, None => Settings::default() });
        *self.config.0.lock().unwrap_or_else(|e| e.into_inner()) = Some((Instant::now(), settings.clone()));
        Ok(settings)
    }
    /// Lays `change` over what is there. A null puts a field back to how it was at first.
    pub async fn change_settings(&self, change: &Value) -> Result<Arc<Settings>> {
        if !change.is_object() { return Err(unprocessable("Send the settings to change as an object.")); }
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        tx.execute("INSERT INTO auth.settings (value) VALUES ($1) ON CONFLICT (one) DO NOTHING", &[&json!(Settings::default())]).await?;
        let mut value: Value = tx.query_one("SELECT value FROM auth.settings FOR UPDATE", &[]).await?.get(0);
        merge(&mut value, change);
        let settings: Settings = serde_json::from_value(value).map_err(|e| unprocessable(format!("These settings cannot be used: {e}.")))?;
        settings.check()?;
        users::roles_exist(&tx, &settings.default_roles).await?;
        tx.execute("UPDATE auth.settings SET value = $1, updated_at = now()", &[&json!(settings)]).await?;
        tx.commit().await?;
        let settings = Arc::new(settings);
        *self.config.0.lock().unwrap_or_else(|e| e.into_inner()) = Some((Instant::now(), settings.clone()));
        Ok(settings)
    }
}
fn merge(into: &mut Value, change: &Value) {
    match (into, change) {
        (Value::Object(into), Value::Object(change)) => for (key, value) in change {
            if value.is_null() { into.remove(key); } else { merge(into.entry(key).or_insert(Value::Null), value); }
        },
        (into, change) => *into = change.clone(),
    }
}
pub async fn providers(client: &impl GenericClient) -> Result<Vec<String>> { Ok(client.query("SELECT name FROM auth.providers WHERE enabled ORDER BY name", &[]).await?.iter().map(|r| r.get(0)).collect()) }
