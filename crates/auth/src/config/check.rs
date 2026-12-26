//! What settings may not be. Checked as a whole after every change.

use kernel::Result;

use super::{redirects::target, settings::Settings};
use crate::{orgs, service::unprocessable};

impl Settings {
    /// Refuses settings that would lock everyone out, or that make no sense together, and names the
    /// field.
    pub fn check(&self) -> Result<()> {
        let wrong = |field: &str, message: &str| Err(unprocessable(format!("{field}: {message}.")));
        if self.project_name.trim().is_empty() || self.project_name.chars().count() > 100 {
            return wrong("project_name", "1 to 100 characters");
        }
        if !(60..=86_400).contains(&self.access_token_seconds) {
            return wrong("access_token_seconds", "from 60 to 86400");
        }
        if !(1..=730).contains(&self.session_days) {
            return wrong("session_days", "from 1 to 730");
        }
        if !(0..=3650).contains(&self.session_max_days) {
            return wrong("session_max_days", "from 0 to 3650");
        }
        if !(1..=1000).contains(&self.max_sessions) {
            return wrong("max_sessions", "from 1 to 1000");
        }
        if !(6..=128).contains(&self.password_policy.min_length) {
            return wrong("password_policy.min_length", "from 6 to 128");
        }
        if !(self.password_policy.min_length.max(16)..=1000)
            .contains(&self.password_policy.max_length)
        {
            return wrong(
                "password_policy.max_length",
                "from 16 to 1000, and no less than the shortest",
            );
        }
        if self.password_policy.min_unique > 32 {
            return wrong("password_policy.min_unique", "from 0 to 32");
        }
        if !(3..=100).contains(&self.lockout.attempts) {
            return wrong("lockout.attempts", "from 3 to 100");
        }
        if !(1..=1440).contains(&self.lockout.minutes) {
            return wrong("lockout.minutes", "from 1 to 1440");
        }
        if self.redirect_urls.len() > 100
            || self.default_roles.len() > 50
            || self.allowed_email_domains.len() > 1000
            || self.blocked_email_domains.len() > 10_000
        {
            return wrong("settings", "a list is too long");
        }
        for url in self
            .redirect_urls
            .iter()
            .chain((!self.site_url.is_empty()).then_some(&self.site_url))
        {
            if target(url).is_none() {
                return wrong(
                    "redirect_urls",
                    &format!("\"{url}\" is not an address people can be sent to"),
                );
            }
        }
        if self.passkey_domain.contains(['/', ':', ' ']) {
            return wrong("passkey_domain", "a domain, like example.com");
        }
        orgs::check_settings(&self.orgs)?;
        for name in [&self.hooks.before_signup, &self.hooks.before_token]
            .into_iter()
            .flatten()
        {
            if name.is_empty() || name.len() > 100 {
                return wrong("hooks", "a function's name");
            }
        }
        Ok(())
    }
}
