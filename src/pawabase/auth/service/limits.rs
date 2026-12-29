//! Counting tries, so that nobody can guess or flood.

use std::{net::IpAddr, time::Duration};

use crate::engine::{Ctx, Result};

use super::state::Svc;

impl Svc {
    /// So many of `what` a minute from one address. A server with a secret key speaks for many
    /// people, so it is not counted.
    pub fn slow(&self, ctx: &Ctx, what: &str, a_minute: u32) -> Result<()> {
        if ctx.credential.is_service() {
            return Ok(());
        }
        self.app.limits.hit(
            &format!("auth:{what}:{}", network(&ctx.ip)),
            a_minute,
            Duration::from_secs(60),
        )
    }

    /// So many of `what` about one thing: an address mail goes to, an account.
    pub fn most(&self, what: &str, about: &str, most: u32, window: Duration) -> Result<()> {
        self.app.limits.hit(&counted(what, about), most, window)
    }

    /// Starts counting from nothing again, after someone showed who they are.
    pub fn forgive(&self, what: &str, about: &str) {
        self.app.limits.forget(&counted(what, about));
    }
}

/// What tries at something are counted under.
pub fn counted(what: &str, about: &str) -> String {
    format!("auth:{what}:{}", crate::engine::crypto::sha256(about))
}

/// One home has a whole /64 of IPv6 addresses.
pub fn network(ip: &str) -> String {
    match ip.parse::<IpAddr>() {
        Ok(IpAddr::V6(v6)) => {
            let s = v6.segments();
            format!("{:x}:{:x}:{:x}:{:x}", s[0], s[1], s[2], s[3])
        }
        _ => ip.to_owned(),
    }
}
