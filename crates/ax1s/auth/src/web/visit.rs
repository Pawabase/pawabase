//! Where someone comes from.

use super::Auth;
use ax1s_core::Result;
use ax1s_http::{FromParts, Needs, Parts, Peer, Use, header};
use std::net::IpAddr;

/// Where someone comes from: an argument for routes that sign in.
#[derive(Debug, Clone, Default)]
pub struct Visit {
    /// Their address. Behind a proxy, set `ip_header` in [`settings!`](crate::settings).
    pub ip: Option<IpAddr>,
    /// What their browser or app calls itself.
    pub agent: Option<String>,
}

impl Visit {
    /// For counting: one home has a whole network of addresses in IPv6.
    pub(super) fn place(&self) -> String {
        match self.ip {
            Some(IpAddr::V6(ip)) if ip.to_ipv4_mapped().is_none() => {
                let [a, b, c, d, ..] = ip.segments();
                format!("{a:x}:{b:x}:{c:x}:{d:x}")
            }
            Some(ip) => ip.to_canonical().to_string(),
            None => "unknown".into(),
        }
    }
}

impl FromParts for Visit {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let Use(auth) = Use::<Auth>::from_parts(parts).await?;
        let text = |name: &str| parts.headers.get(name)?.to_str().ok();
        let agent = text(header::USER_AGENT.as_str());
        let agent = agent.map(|agent| agent.chars().take(300).collect());
        // Of a list, the last is the one that our own proxy wrote.
        let ip = auth
            .site
            .ip_header
            .as_deref()
            .and_then(|name| text(name)?.rsplit(',').next()?.trim().parse().ok());
        let ip = match ip {
            Some(ip) => Some(ip),
            None => Peer::from_parts(parts).await.ok().map(|Peer(peer)| peer.ip()),
        };
        Ok(Self { ip, agent })
    }

    fn needs(needs: &mut Needs) {
        needs.add::<Auth>();
    }
}
