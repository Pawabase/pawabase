//! Checking what people say about themselves.

use kernel::Result;
use serde_json::{Map, Value, json};

use crate::service::unprocessable;

/// An address as it is kept and compared. Plain letters only: look-alikes must not be taken for
/// each other.
pub fn email(given: &str) -> Result<String> {
    let email = given.trim().to_ascii_lowercase();
    let good = email.len() <= 254
        && email
            .bytes()
            .all(|b| b.is_ascii_graphic() && !b"<>()[]\\,;:\"".contains(&b))
        && email.split_once('@').is_some_and(|(name, domain)| {
            !name.is_empty()
                && name.len() <= 64
                && !name.starts_with('.')
                && !name.ends_with('.')
                && !domain.contains('@')
                && domain.contains('.')
                && domain.split('.').all(|part| {
                    !part.is_empty()
                        && part.len() <= 63
                        && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                })
        });
    if good {
        Ok(email)
    } else {
        Err(unprocessable("A valid email address is needed.")
            .code("invalid_email")
            .details(json!([{"field": "email", "message": "must be a valid email address"}])))
    }
}

/// A name of at most 200 characters, without line breaks. It may be empty.
pub fn name(given: &str) -> Result<String> {
    let name = given.trim();
    if name.chars().count() > 200 || name.chars().any(char::is_control) {
        return Err(unprocessable("A name has at most 200 characters."));
    }
    Ok(name.into())
}

/// Profile data: a JSON object of at most 32 KB.
pub fn metadata(value: &Value) -> Result<&Map<String, Value>> {
    let map = value
        .as_object()
        .ok_or_else(|| unprocessable("Profile data is an object."))?;
    if value.to_string().len() > 32 << 10 {
        return Err(unprocessable("Profile data takes at most 32 KB."));
    }
    Ok(map)
}

/// The address of a picture. An empty one takes the picture away.
pub fn avatar(url: &str) -> Result<Option<String>> {
    if url.is_empty() {
        return Ok(None);
    }
    if url.len() > 2000
        || !url::Url::parse(url).is_ok_and(|u| matches!(u.scheme(), "https" | "http"))
    {
        return Err(unprocessable("A picture is a web address."));
    }
    Ok(Some(url.into()))
}

/// A username in small letters. Capitals make no difference.
pub fn username(given: &str) -> Result<String> {
    let name = given.trim().to_ascii_lowercase();
    if !(2..=40).contains(&name.len())
        || !name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    {
        return Err(unprocessable(
            "A username is 2 to 40 letters, digits, dots, dashes and underscores.",
        )
        .details(json!([
            {
                "field": "username",
                "message": "must be 2 to 40 letters, digits, dots, dashes and underscores",
            },
        ])));
    }
    Ok(name)
}

/// One nobody chose. Always with something random, so it does not tell who else is here.
pub fn made_up_username(email: &str) -> String {
    let base: String = email
        .split('@')
        .next()
        .unwrap_or_default()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || "._-".contains(*c))
        .take(24)
        .collect();
    format!(
        "{}.{}",
        if base.is_empty() { "user" } else { &base },
        hex_word()
    )
}

/// Ten random characters.
fn hex_word() -> String {
    format!("{:010x}", rand::random::<u64>() >> 24)
}

/// An id for an account, an admin or a session.
pub fn new_id() -> String {
    uuid::Uuid::new_v4().to_string()
}
