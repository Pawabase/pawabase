//! What a code can be for, and how long it works. A code for one purpose never works for another.

/// A sign-up that waits for its address to be confirmed. The account is in the code's data until
/// then.
pub const SIGNUP: &str = "signup";

/// Confirming the address of an account.
pub const VERIFY: &str = "verify";

/// A link to sign in with.
pub const MAGIC: &str = "magic";

/// Choosing a new password.
pub const RECOVERY: &str = "recovery";

/// Confirming a new address.
pub const EMAIL_CHANGE: &str = "email_change";

/// Six digits to sign in with.
pub const EMAIL_CODE: &str = "email_code";

/// A sign-in that waits for its second step.
pub const MFA: &str = "mfa";

/// A sign-in that waits for a second step to be set up.
pub const MFA_SETUP: &str = "mfa_setup";

/// Six digits for the second step.
pub const MFA_EMAIL: &str = "mfa_email";

/// Adding a provider to an account.
pub const LINK: &str = "link";

/// A trip to a provider, until the browser comes back.
pub const OAUTH: &str = "oauth";

/// What an app trades for a session after such a trip.
pub const EXCHANGE: &str = "exchange";

/// Adding a passkey.
pub const PASSKEY_NEW: &str = "passkey_new";

/// Signing in with a passkey.
pub const PASSKEY_USE: &str = "passkey_use";

/// How long each works, in seconds.
pub fn lifetime(purpose: &str) -> i64 {
    match purpose {
        SIGNUP | VERIFY | EMAIL_CHANGE => 86_400,
        RECOVERY => 3600,
        MAGIC | MFA_SETUP => 900,
        EXCHANGE => 60,
        LINK | PASSKEY_NEW | PASSKEY_USE => 300,
        _ => 600,
    }
}
