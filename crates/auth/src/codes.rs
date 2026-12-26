//! What works once: a link's token, a code. Only its hash is kept, and one statement both finds it and uses it up.

use deadpool_postgres::GenericClient;
use kernel::{Error, Result, crypto::{sha256, word}};
use serde_json::{Value, json};
use tokio_postgres::Row;
use crate::service::Svc;

pub const SIGNUP: &str = "signup";
pub const VERIFY: &str = "verify";
pub const MAGIC: &str = "magic";
pub const RECOVERY: &str = "recovery";
pub const EMAIL_CHANGE: &str = "email_change";
pub const EMAIL_CODE: &str = "email_code";
pub const MFA: &str = "mfa";
pub const MFA_SETUP: &str = "mfa_setup";
pub const MFA_EMAIL: &str = "mfa_email";
pub const LINK: &str = "link";
pub const OAUTH: &str = "oauth";
pub const EXCHANGE: &str = "exchange";
pub const PASSKEY_NEW: &str = "passkey_new";
pub const PASSKEY_USE: &str = "passkey_use";
/// Wrong tries at one code or one second step.
pub const TRIES: i32 = 5;

/// How long each works, in seconds.
pub fn lifetime(purpose: &str) -> i64 {
    match purpose { SIGNUP | VERIFY | EMAIL_CHANGE => 86_400, RECOVERY => 3600, MAGIC | MFA_SETUP => 900, EXCHANGE => 60, LINK | PASSKEY_NEW | PASSKEY_USE => 300, _ => 600 }
}
pub struct Code { pub user_id: Option<String>, pub email: Option<String>, pub data: Value }
impl Code { fn read(r: &Row) -> Self { Self { user_id: r.get(0), email: r.get(1), data: r.get(2) } } }

pub fn spent() -> Error { Error::invalid("This link or code does not work any more. Ask for a new one.").code("invalid_code") }
pub fn wrong_code() -> Error { Error::invalid("The code is not right.").code("invalid_code") }

/// Writes one down. Without a hash it cannot be used yet: who sends the mail gives it one.
pub async fn put(client: &impl GenericClient, purpose: &str, hash: Option<&str>, user: Option<&str>, email: Option<&str>, data: &Value) -> Result<String> {
    let id = kernel::id();
    let sql = client.prepare_cached("INSERT INTO auth.codes (id, purpose, hash, user_id, email, data, expires_at) VALUES ($1, $2, $3, $4, $5, $6, now() + make_interval(secs => $7))").await?;
    client.execute(&sql, &[&id, &purpose, &hash, &user, &email, data, &(lifetime(purpose) as f64)]).await?;
    Ok(id)
}
/// Makes a token, and gives it back: this is the only time it is seen.
pub async fn issue(client: &impl GenericClient, purpose: &str, user: Option<&str>, email: Option<&str>, data: &Value) -> Result<String> {
    let token = word(32);
    put(client, purpose, Some(&sha256(&token)), user, email, data).await?;
    Ok(token)
}
/// Uses a token up. Of two that come at once, one gets it.
pub async fn take(client: &impl GenericClient, purpose: &str, token: &str) -> Result<Code> {
    let sql = client.prepare_cached("UPDATE auth.codes SET used_at = now() WHERE hash = $1 AND purpose = $2 AND used_at IS NULL AND expires_at > now() RETURNING user_id, email, data").await?;
    client.query_opt(&sql, &[&sha256(token), &purpose]).await?.as_ref().map(Code::read).ok_or_else(spent)
}
/// Looks at a token without using it.
pub async fn look(client: &impl GenericClient, purpose: &str, token: &str) -> Result<Code> {
    client.query_opt("SELECT user_id, email, data FROM auth.codes WHERE hash = $1 AND purpose = $2 AND used_at IS NULL AND expires_at > now()", &[&sha256(token), &purpose]).await?.as_ref().map(Code::read).ok_or_else(spent)
}
/// Every link and code out there for an account stops working: how it is signed in to has changed.
pub async fn void(client: &impl GenericClient, user: &str, email: Option<&str>) -> Result<()> {
    client.execute("UPDATE auth.codes SET used_at = now() WHERE used_at IS NULL AND (user_id = $1 OR email = $1 OR email = $2)", &[&user, &email]).await?;
    Ok(())
}
/// Counts a try at what a token leads to, without using it up.
pub async fn try_at(client: &impl GenericClient, purpose: &str, token: &str) -> Result<Code> {
    let sql = client.prepare_cached("UPDATE auth.codes SET attempts = attempts + 1 WHERE hash = $1 AND purpose = $2 AND used_at IS NULL AND expires_at > now() AND attempts < $3 RETURNING user_id, email, data").await?;
    client.query_opt(&sql, &[&sha256(token), &purpose, &TRIES]).await?.as_ref().map(Code::read).ok_or_else(spent)
}

impl Svc {
    /// Six digits can all be tried, so their hash needs something only this server knows.
    fn digits_hash(&self, purpose: &str, about: &str, code: &str) -> String { self.derive("code", &format!("{purpose}\0{about}\0{code}")) }
    /// Makes six digits about an address or an account; earlier ones stop working.
    pub async fn new_digits(&self, client: &impl GenericClient, purpose: &str, about: &str, data: &Value) -> Result<String> {
        let code = format!("{:06}", rand::random_range(0..1_000_000));
        client.execute("UPDATE auth.codes SET used_at = now() WHERE email = $1 AND purpose = $2 AND used_at IS NULL", &[&about, &purpose]).await?;
        put(client, purpose, Some(&self.digits_hash(purpose, about, &code)), None, Some(about), data).await?;
        Ok(code)
    }
    /// Tries six digits: the same statement counts the try and, when they are right, uses them up.
    pub async fn take_digits(&self, client: &impl GenericClient, purpose: &str, about: &str, code: &str) -> Result<Option<Code>> {
        let hash = self.digits_hash(purpose, about, code.trim());
        let sql = client.prepare_cached("UPDATE auth.codes SET attempts = attempts + 1, used_at = CASE WHEN hash = $3 THEN now() END
            WHERE email = $1 AND purpose = $2 AND used_at IS NULL AND expires_at > now() AND attempts < $4 RETURNING user_id, email, data, used_at IS NOT NULL").await?;
        Ok(client.query(&sql, &[&about, &purpose, &hash, &TRIES]).await?.iter().find(|r| r.get(3)).map(Code::read))
    }
}
pub fn nothing() -> Value { json!({}) }
