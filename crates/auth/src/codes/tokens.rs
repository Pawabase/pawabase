//! Long random tokens: made, looked at, tried and used up.

use deadpool_postgres::GenericClient;
use kernel::{
    Error, Result,
    crypto::{sha256, word},
};
use serde_json::{Value, json};
use tokio_postgres::Row;

use super::purposes::lifetime;

/// Wrong tries at one code or one second step.
pub const TRIES: i32 = 5;

/// What was written down with a code: about whom, and what for.
pub struct Code {
    pub user_id: Option<String>,
    pub email: Option<String>,
    pub data: Value,
}

impl Code {
    pub fn read(row: &Row) -> Self {
        Self {
            user_id: row.get(0),
            email: row.get(1),
            data: row.get(2),
        }
    }
}

/// The answer to a code that was used, is too old or never was. Which of these it is stays unsaid.
pub fn spent() -> Error {
    Error::invalid("This link or code does not work any more. Ask for a new one.")
        .code("invalid_code")
}

/// The answer to wrong digits.
pub fn wrong_code() -> Error {
    Error::invalid("The code is not right.").code("invalid_code")
}

/// For codes that need no data.
pub fn nothing() -> Value {
    json!({})
}

/// Writes one down. Without a hash it cannot be used yet: who sends the mail gives it one.
pub async fn put(
    client: &impl GenericClient,
    purpose: &str,
    hash: Option<&str>,
    user: Option<&str>,
    email: Option<&str>,
    data: &Value,
) -> Result<String> {
    let id = kernel::id();
    let sql = client
        .prepare_cached(
            "INSERT INTO auth.codes (id, purpose, hash, user_id, email, data, expires_at) \
                VALUES ($1, $2, $3, $4, $5, $6, now() + make_interval(secs => $7))",
        )
        .await?;
    client
        .execute(
            &sql,
            &[
                &id,
                &purpose,
                &hash,
                &user,
                &email,
                data,
                &(lifetime(purpose) as f64),
            ],
        )
        .await?;
    Ok(id)
}

/// Makes a token, and gives it back: this is the only time it is seen.
pub async fn issue(
    client: &impl GenericClient,
    purpose: &str,
    user: Option<&str>,
    email: Option<&str>,
    data: &Value,
) -> Result<String> {
    let token = word(32);
    put(client, purpose, Some(&sha256(&token)), user, email, data).await?;
    Ok(token)
}

/// Uses a token up. Of two that come at once, one gets it.
pub async fn take(client: &impl GenericClient, purpose: &str, token: &str) -> Result<Code> {
    let sql = client
        .prepare_cached(
            "UPDATE auth.codes SET used_at = now() \
                WHERE hash = $1 AND purpose = $2 \
                AND used_at IS NULL AND expires_at > now() \
                RETURNING user_id, email, data",
        )
        .await?;
    client
        .query_opt(&sql, &[&sha256(token), &purpose])
        .await?
        .as_ref()
        .map(Code::read)
        .ok_or_else(spent)
}

/// Looks at a token without using it.
pub async fn look(client: &impl GenericClient, purpose: &str, token: &str) -> Result<Code> {
    client
        .query_opt(
            "SELECT user_id, email, data FROM auth.codes \
                WHERE hash = $1 AND purpose = $2 \
                AND used_at IS NULL AND expires_at > now()",
            &[&sha256(token), &purpose],
        )
        .await?
        .as_ref()
        .map(Code::read)
        .ok_or_else(spent)
}

/// Counts a try at what a token leads to, without using it up.
pub async fn try_at(client: &impl GenericClient, purpose: &str, token: &str) -> Result<Code> {
    let sql = client
        .prepare_cached(
            "UPDATE auth.codes SET attempts = attempts + 1 \
                WHERE hash = $1 AND purpose = $2 \
                AND used_at IS NULL AND expires_at > now() \
                AND attempts < $3 RETURNING user_id, email, data",
        )
        .await?;
    client
        .query_opt(&sql, &[&sha256(token), &purpose, &TRIES])
        .await?
        .as_ref()
        .map(Code::read)
        .ok_or_else(spent)
}

/// Every link and code out there for an account stops working: how it is signed in to has changed.
pub async fn void(client: &impl GenericClient, user: &str, email: Option<&str>) -> Result<()> {
    client
        .execute(
            "UPDATE auth.codes SET used_at = now() \
                WHERE used_at IS NULL AND (user_id = $1 OR email = $1 OR email = $2)",
            &[&user, &email],
        )
        .await?;
    Ok(())
}
