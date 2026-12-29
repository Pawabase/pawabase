//! Bot protection: a check that a request comes from somebody's browser or app, and not a script.
//!
//! - `settings` is what an admin chose: always, or only for whoever looks like an attack.
//! - `memory` counts what addresses do, for `risk` to judge.
//! - `puzzle` is the check of our own, some work for a browser; `provider` asks Turnstile,
//!   hCaptcha or reCAPTCHA about theirs.
//! - `decide` says whether one request may go on, and `guard` asks it for every address of
//!   signing in that needs no session.
//! - `form` is the same for the app's own forms: a solved check is swapped for a pass, which the
//!   form's server asks us about. `signed` makes passes, and what spares people a second check.

mod decide;
mod form;
mod guard;
mod memory;
mod provider;
mod puzzle;
mod risk;
mod settings;
mod signed;

use std::time::Duration;

use crate::engine::{net, settings::Settings as Server};

pub use decide::Asked;
pub use form::{prepare, redeem, site_verify};
pub use guard::guard;
pub use memory::Memory;
pub use provider::{health, try_keys};
pub use settings::{Captcha, MASKED, seal_secret};

/// The addresses of signing in that can be guarded, and what they are called in the settings.
/// `signin` is a password only: the other grants of that address are never asked.
pub const ACTIONS: [(&str, &str); 7] = [
    ("signup", "/auth/v1/signup"),
    ("signin", "/auth/v1/token"),
    ("magic_link", "/auth/v1/magic-link"),
    ("email_code", "/auth/v1/email-code"),
    ("recover", "/auth/v1/recover"),
    ("verify_resend", "/auth/v1/verify/request"),
    ("anonymous", "/auth/v1/anonymous"),
];

/// Nobody's sign-in waits longer for someone else's service.
const PATIENCE: Duration = Duration::from_secs(4);

/// What bot protection keeps while the server runs.
pub struct State {
    pub memory: Memory,
    http: reqwest::Client,
    /// Asked instead of the provider's own address, when the server's settings name one.
    instead: Option<String>,
}

impl State {
    pub fn new(server: &Server) -> Self {
        Self {
            memory: Memory::default(),
            http: net::public_client(true, PATIENCE),
            instead: server.captcha_verify_url.clone(),
        }
    }
}

/// Whether this is one of the app's own forms, and not a way to sign in.
fn is_form(action: &str) -> bool {
    ACTIONS.iter().all(|(name, _)| *name != action)
}

/// Whether something can be called so: a way to sign in, or a form's name.
pub fn is_action(name: &str) -> bool {
    name.len() <= 32
        && name.starts_with(|c: char| c.is_ascii_lowercase())
        && name.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_' | b'-'))
}
