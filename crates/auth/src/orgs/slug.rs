//! The short name an organization or a team has in addresses.

use kernel::Result;
use serde_json::json;

use crate::service::unprocessable;

/// Checks one: 2 to 63 small letters, digits and dashes.
pub fn check_slug(given: &str) -> Result<()> {
    let good = (2..=63).contains(&given.len())
        && !given.starts_with('-')
        && given
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-');
    if good {
        Ok(())
    } else {
        Err(
            unprocessable("A slug is 2 to 63 lowercase letters, digits and dashes.").details(
                json!([
                    {
                        "field": "slug",
                        "message": "must be 2 to 63 lowercase letters, digits and dashes",
                    },
                ]),
            ),
        )
    }
}
