//! How a new project starts out. A setting that was removed goes back to this.

use super::settings::{
    ApiKeys, Devices, HookNames, Lockout, Machines, Methods, Mfa, Orgs, PasswordPolicy, Settings,
    TokenClaims,
};
use crate::auth::{
    captcha::Captcha,
    signup::{Form, Terms},
};

impl Default for Settings {
    fn default() -> Self {
        Self {
            project_name: "Pawabase".into(),
            signup_enabled: true,
            email_verification_required: None,
            methods: Methods::default(),
            password_policy: PasswordPolicy::default(),
            access_token_seconds: 600,
            session_days: 30,
            session_max_days: 0,
            max_sessions: 50,
            lockout: Lockout::default(),
            site_url: String::new(),
            redirect_urls: vec![],
            default_roles: vec![],
            allowed_email_domains: vec![],
            blocked_email_domains: vec![],
            passkey_domain: String::new(),
            mfa: Mfa::default(),
            devices: Devices::default(),
            api_keys: ApiKeys::default(),
            machines: Machines::default(),
            orgs: Orgs::default(),
            hooks: HookNames::default(),
            signup_form: Form::default(),
            terms: Terms::default(),
            token_claims: TokenClaims::default(),
            token_profiles: vec![],
            captcha: Captcha::default(),
        }
    }
}

impl Default for Methods {
    fn default() -> Self {
        Self {
            password: true,
            magic_link: true,
            email_code: false,
            anonymous: false,
            passkeys: false,
        }
    }
}

impl Default for PasswordPolicy {
    fn default() -> Self {
        Self {
            min_length: 8,
            max_length: 128,
            upper: false,
            lower: false,
            digit: false,
            symbol: false,
            min_unique: 0,
            no_common: false,
            no_personal: false,
            check_leaks: false,
            history: 0,
            max_age_days: 0,
        }
    }
}

impl Default for Lockout {
    fn default() -> Self {
        Self { attempts: 10, minutes: 15 }
    }
}

impl Default for Mfa {
    fn default() -> Self {
        Self { enabled: true, email: false, required: false, required_admins: false, grace_days: 0 }
    }
}

impl Default for Devices {
    fn default() -> Self {
        Self { track: true, notify_new: false, remember_days: 0, max_per_user: 0 }
    }
}

impl Default for ApiKeys {
    fn default() -> Self {
        Self { enabled: false, max_per_user: 10, max_days: 365, scoped: true }
    }
}

impl Default for Machines {
    fn default() -> Self {
        Self {
            enabled: false,
            max_machines: 25,
            max_keys_per_machine: 5,
            max_days: 365,
            token_minutes: 15,
        }
    }
}

impl Default for Orgs {
    fn default() -> Self {
        Self {
            create: true,
            max_per_user: 20,
            custom_roles: true,
            max_custom_roles: 20,
            domains: true,
            roles: vec![],
            permissions: vec![],
        }
    }
}
