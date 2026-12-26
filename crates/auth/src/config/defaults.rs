//! How a new project starts out. A setting that was removed goes back to this.

use super::settings::{HookNames, Lockout, Methods, Mfa, Orgs, PasswordPolicy, Settings};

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
            orgs: Orgs::default(),
            hooks: HookNames::default(),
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
        }
    }
}

impl Default for Lockout {
    fn default() -> Self {
        Self {
            attempts: 10,
            minutes: 15,
        }
    }
}

impl Default for Mfa {
    fn default() -> Self {
        Self {
            enabled: true,
            email: false,
            required: false,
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
            roles: vec![],
            permissions: vec![],
        }
    }
}
