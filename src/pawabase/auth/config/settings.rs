//! The settings themselves, as an admin writes them.
//!
//! A field nobody knows is refused, so a spelling mistake is not taken for a setting that works.

use serde::{Deserialize, Serialize};

use crate::auth::{
    captcha::Captcha,
    profiles::TokenProfile,
    service::Svc,
    signup::{Form, Terms},
};

/// Everything an admin can choose about signing in.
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
    pub devices: Devices,
    pub api_keys: ApiKeys,
    pub machines: Machines,
    pub orgs: Orgs,
    pub hooks: HookNames,
    /// What someone who signs up is asked.
    pub signup_form: Form,
    /// The documents people accept.
    pub terms: Terms,
    /// Which profile data access tokens carry.
    pub token_claims: TokenClaims,
    /// Tokens for other services.
    pub token_profiles: Vec<TokenProfile>,
    /// Bot protection.
    pub captcha: Captcha,
}

/// Which profile data is copied into access tokens, as `profile`. People write it themselves, so
/// policies must not trust it.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TokenClaims {
    /// Only what the sign-up form lists under `claims`.
    #[default]
    Listed,
    All,
}

/// Which ways to sign in are open.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Methods {
    pub password: bool,
    pub magic_link: bool,
    pub email_code: bool,
    pub anonymous: bool,
    pub passkeys: bool,
}

/// What a password must have.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct PasswordPolicy {
    pub min_length: usize,
    pub max_length: usize,
    pub upper: bool,
    pub lower: bool,
    pub digit: bool,
    pub symbol: bool,
    /// So many different characters.
    pub min_unique: usize,
    /// Not one everybody tries first.
    pub no_common: bool,
    /// Not with their own name or address in it.
    pub no_personal: bool,
    /// Not one that was found in a data leak.
    pub check_leaks: bool,
    /// Not one of their last so many; 0 for any.
    pub history: usize,
    /// So many days, and a new one has to be chosen; 0 for never.
    pub max_age_days: i64,
}

/// So many wrong tries at one account, and it takes none for a while.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Lockout {
    pub attempts: u32,
    pub minutes: u64,
}

/// The second step.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Mfa {
    pub enabled: bool,
    /// Codes by email count as a second step.
    pub email: bool,
    pub required: bool,
    /// Required only of administrators: people with the role `admin` or `owner`, in the project or
    /// in an organization.
    pub required_admins: bool,
    /// A new account may do without for so many days.
    pub grace_days: i64,
}

/// Where people sign in from.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Devices {
    pub track: bool,
    /// A mail to them when it is somewhere new.
    pub notify_new: bool,
    /// So many days a device may skip the second step after showing it once; 0 for never.
    pub remember_days: i64,
    /// The one seen longest ago is forgotten when someone has more; 0 for any number.
    pub max_per_user: i64,
}

/// Keys people make to call the project as themselves.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct ApiKeys {
    pub enabled: bool,
    pub max_per_user: i64,
    /// The longest one may live; 0 for ever.
    pub max_days: i64,
    /// One may be limited to some permissions.
    pub scoped: bool,
}

/// Services and AI agents that call the project as themselves.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Machines {
    pub enabled: bool,
    pub max_machines: i64,
    pub max_keys_per_machine: i64,
    /// The longest a key may live; 0 for ever.
    pub max_days: i64,
    pub token_minutes: i64,
}

/// Organizations: who may make them, and what roles they have.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Orgs {
    pub create: bool,
    pub max_per_user: i64,
    pub custom_roles: bool,
    pub max_custom_roles: i64,
    /// Members may prove an email domain is their organization's.
    pub domains: bool,
    /// Roles every organization has.
    pub roles: Vec<OrgRole>,
    /// What the app's own roles can allow.
    pub permissions: Vec<OrgPermission>,
}

/// A role that every organization has.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OrgRole {
    pub key: String,
    pub name: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub permissions: Vec<String>,
}

/// Something the app's own roles can allow, like `invoices.write`.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OrgPermission {
    pub key: String,
    #[serde(default)]
    pub description: String,
}

/// The project's own functions that are asked during sign-in. See `hooks`.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct HookNames {
    pub before_signup: Option<String>,
    pub before_token: Option<String>,
}

impl Settings {
    /// Whether an address must be confirmed. When nobody chose, it must be as soon as the project
    /// can send mail.
    pub fn verification_required(&self, svc: &Svc) -> bool {
        self.email_verification_required.unwrap_or_else(|| svc.app.can_mail())
    }
}
