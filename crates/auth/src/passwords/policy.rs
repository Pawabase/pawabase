//! Whether a new password is good enough.

use kernel::Result;

use super::hashing::LONGEST;
use crate::{config::PasswordPolicy, service::unprocessable};

/// What guessers try first; digits and marks at the end do not make one of these another.
const COMMON: [&str; 64] = [
    "password",
    "passw0rd",
    "p@ssword",
    "p@ssw0rd",
    "123456",
    "1234567",
    "12345678",
    "123456789",
    "1234567890",
    "111111",
    "000000",
    "123123",
    "654321",
    "qwerty",
    "qwertyuiop",
    "qwerty123",
    "1q2w3e4r",
    "1qaz2wsx",
    "asdfgh",
    "asdfghjkl",
    "zxcvbn",
    "zxcvbnm",
    "abc",
    "abcd",
    "abcdef",
    "abcdefg",
    "letmein",
    "welcome",
    "admin",
    "administrator",
    "root",
    "login",
    "user",
    "guest",
    "test",
    "testing",
    "changeme",
    "secret",
    "master",
    "iloveyou",
    "sunshine",
    "princess",
    "monkey",
    "dragon",
    "football",
    "baseball",
    "superman",
    "batman",
    "shadow",
    "michael",
    "jordan",
    "trustno",
    "whatever",
    "freedom",
    "starwars",
    "computer",
    "internet",
    "samsung",
    "google",
    "hello",
    "helloworld",
    "jesus",
    "pokemon",
    "access",
];

impl PasswordPolicy {
    /// Refuses a password and names everything that is missing at once, so nobody has to try again
    /// for each rule.
    pub fn check(&self, password: &str, email: &str) -> Result<()> {
        let mut problems = Vec::new();
        if password.chars().count() < self.min_length {
            problems.push(format!("at least {} characters", self.min_length));
        }
        if password.chars().count() > self.max_length.min(LONGEST) {
            problems.push(format!(
                "at most {} characters",
                self.max_length.min(LONGEST)
            ));
        }
        if self.min_unique > 0
            && password
                .chars()
                .collect::<std::collections::HashSet<_>>()
                .len()
                < self.min_unique
        {
            problems.push(format!("at least {} different characters", self.min_unique));
        }
        let low = password.to_lowercase();
        if self.no_common
            && COMMON.contains(
                &low.trim_end_matches(|c: char| c.is_ascii_digit() || "!.?@#$".contains(c)),
            )
            || self.no_common && COMMON.contains(&low.as_str())
        {
            problems.push("something other people do not use too".into());
        }
        if self.no_personal
            && email
                .split('@')
                .next()
                .unwrap_or_default()
                .split(['.', '_', '-', '+'])
                .any(|p| p.chars().count() >= 3 && low.contains(&p.to_lowercase()))
        {
            problems.push("nothing from your name or email address".into());
        }
        for (wanted, found, what) in [
            (
                self.upper,
                password.chars().any(char::is_uppercase),
                "an uppercase letter",
            ),
            (
                self.lower,
                password.chars().any(char::is_lowercase),
                "a lowercase letter",
            ),
            (
                self.digit,
                password.chars().any(|c| c.is_ascii_digit()),
                "a number",
            ),
            (
                self.symbol,
                password.chars().any(|c| !c.is_alphanumeric()),
                "a symbol",
            ),
        ] {
            if wanted && !found {
                problems.push(what.into());
            }
        }
        if !email.is_empty() && password.eq_ignore_ascii_case(email) {
            problems.push("something other than your email address".into());
        }
        if problems.is_empty() {
            return Ok(());
        }
        let message = format!("The password needs {}.", problems.join(", "));
        Err(unprocessable(message.clone())
            .code("weak_password")
            .details(serde_json::json!([{"field": "password", "message": message}])))
    }
}
