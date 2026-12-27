//! Passwords that others already have.

use super::web::Web;
use ax1s_core::{Error, Result};
use ring::digest;
use std::fmt::Write;

/// Asks Have I Been Pwned whether a password has leaked somewhere. It only sends the first five
/// letters of a hash, which hundreds of passwords share, so nobody learns which one you mean.
///
/// ```no_run
/// # async fn run(password: &str) -> ax1s_core::Result {
/// use ax1s_auth::Breaches;
///
/// Breaches::new()?.check(password).await?; // the error is for the user
/// # Ok(()) }
/// ```
#[derive(Clone)]
pub struct Breaches(Web);

impl Breaches {
    /// Ready to ask.
    pub fn new() -> Result<Self> {
        Web::new().map(Self)
    }

    /// How often this password was seen.
    pub async fn count(&self, password: &str) -> Result<u64> {
        let hash = digest::digest(&digest::SHA1_FOR_LEGACY_USE_ONLY, password.as_bytes());
        let hash = hash.as_ref().iter().fold(String::new(), |mut text, byte| {
            let _ = write!(text, "{byte:02X}");
            text
        });
        let (start, rest) = hash.split_at(5);
        let url = format!("https://api.pwnedpasswords.com/range/{start}");
        // With padding, the length of the answer says nothing either.
        let answer = self.0.0.get(url).header("add-padding", "true").send();
        let list = async { answer.await?.error_for_status()?.text().await }.await;
        let list = list.map_err(|error| {
            Error::unavailable("The list of leaked passwords did not answer.").because(error)
        })?;
        Ok(find(&list, rest))
    }

    /// An error when it was seen. When the list does not answer, that is only logged: nobody
    /// should have to wait for it.
    pub async fn check(&self, password: &str) -> Result {
        match self.count(password).await {
            Ok(0) => Ok(()),
            Ok(_) => Err(Error::invalid(
                "This password has leaked from another website. Choose one that you use nowhere else.",
            )
            .code("leaked_password")),
            Err(error) => {
                tracing::warn!("{error:?}");
                Ok(())
            }
        }
    }
}

fn find(list: &str, rest: &str) -> u64 {
    let mut lines = list.lines().filter_map(|line| line.trim().split_once(':'));
    lines.find(|(hash, _)| *hash == rest).and_then(|(_, count)| count.parse().ok()).unwrap_or(0)
}

#[cfg(test)]
mod tests {
    #[test]
    fn finds_a_hash_in_the_list() {
        let list =
            "0018A45C4D1DEF81644B54AB7F969B88D65:21\r\n00D4F6E8FA6EECAD2A3AA415EEC418D38EC:2";
        assert_eq!(super::find(list, "00D4F6E8FA6EECAD2A3AA415EEC418D38EC"), 2);
        assert_eq!(super::find(list, "00D4"), 0);
    }
}
