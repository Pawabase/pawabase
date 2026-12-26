//! Names and search words, as people type them.

use kernel::Result;

use super::body::unprocessable;
use crate::users;

/// Text as it is, inside a LIKE.
pub fn like(text: &str) -> String {
    format!(
        "%{}%",
        text.replace('\\', "\\\\")
            .replace('%', "\\%")
            .replace('_', "\\_")
    )
}

/// The name of an organization, a role or a team: like a person's, but it may not be empty.
pub fn title(given: &str) -> Result<String> {
    let name = users::name(given)?;
    if name.is_empty() {
        Err(unprocessable("A name is needed."))
    } else {
        Ok(name)
    }
}
