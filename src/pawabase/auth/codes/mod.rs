//! What works once: a link's token, a code. Only its hash is kept, and one statement both finds it
//! and uses it up.

mod digits;
mod purposes;
mod tokens;

pub use purposes::{
    EMAIL_CHANGE, EMAIL_CODE, EXCHANGE, LINK, MAGIC, MFA, MFA_EMAIL, MFA_SETUP, OAUTH, PASSKEY_NEW,
    PASSKEY_USE, RECOVERY, SIGNUP, VERIFY, lifetime,
};
pub use tokens::{Code, issue, look, nothing, put, spent, take, try_at, void, wrong_code};
