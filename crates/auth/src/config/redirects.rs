//! Where people may be sent, and whose addresses may sign up.
//!
//! Tokens travel in the address someone is sent back to. An address nobody named would hand them to
//! a stranger.

use kernel::{Error, Result};
use url::Url;

use super::settings::Settings;

impl Settings {
    /// Where someone may be sent with their tokens: only an address an admin named, or below it.
    /// Without a wish it is the site's address, when there is one.
    ///
    /// Scheme, host and port must be the same. The path must be the same or start with it at a `/`,
    /// so `/app` does not let `/apples` through.
    pub fn redirect(&self, given: Option<&str>) -> Result<Option<String>> {
        let Some(given) = given.filter(|g| !g.is_empty()) else {
            return Ok((!self.site_url.is_empty()).then(|| self.site_url.clone()));
        };
        let refused = || {
            Error::invalid("redirect_to is not one of this project's allowed addresses.")
                .code("redirect_not_allowed")
        };
        let wanted = target(given).ok_or_else(refused)?;
        let fits = |base: &Url| {
            let below = base.path().trim_end_matches('/');
            base.scheme() == wanted.scheme()
                && base.host_str() == wanted.host_str()
                && base.port_or_known_default() == wanted.port_or_known_default()
                && (wanted.path() == base.path()
                    || wanted.path() == below
                    || wanted
                        .path()
                        .strip_prefix(below)
                        .is_some_and(|rest| rest.starts_with('/')))
        };
        if std::iter::once(&self.site_url)
            .chain(&self.redirect_urls)
            .filter_map(|u| target(u))
            .any(|base| fits(&base))
        {
            Ok(Some(wanted.into()))
        } else {
            Err(refused())
        }
    }

    /// Refuses a sign-up from a domain that is blocked, or that is missing from the list of allowed
    /// ones.
    pub fn email_refused(&self, email: &str) -> Result<()> {
        let domain = email.rsplit('@').next().unwrap_or_default();
        let has = |list: &[String]| {
            list.iter().any(|d| {
                d.trim()
                    .trim_start_matches('@')
                    .eq_ignore_ascii_case(domain)
            })
        };
        if has(&self.blocked_email_domains)
            || !self.allowed_email_domains.is_empty() && !has(&self.allowed_email_domains)
        {
            return Err(
                Error::forbidden("Addresses at that domain cannot sign up here.")
                    .code("email_domain_not_allowed"),
            );
        }
        Ok(())
    }
}

/// An address a browser or an app can be sent to, without its fragment.
pub fn target(url: &str) -> Option<Url> {
    if url.len() > 2000 || url.contains(|c: char| c.is_control() || c == '\\' || c == ' ') {
        return None;
    }
    let mut url = Url::parse(url).ok()?;
    if matches!(
        url.scheme(),
        "javascript" | "data" | "vbscript" | "file" | "blob" | "about" | "ftp" | "ws" | "wss"
    ) || !url.username().is_empty()
        || url.password().is_some()
    {
        return None;
    }
    // an app's own scheme needs something after it that can be compared
    if url.cannot_be_a_base() {
        return None;
    }
    url.set_fragment(None);
    Some(url)
}
