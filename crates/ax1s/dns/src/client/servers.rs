//! Addresses of DNS servers.

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};

/// The port DNS servers listen on.
pub(super) const PORT: u16 = 53;

/// The address of a DNS server. Without a port it is port 53.
pub trait IntoServer {
    /// # Panics
    /// When a text in the code is not an address.
    fn into_server(self) -> SocketAddr;
}

impl IntoServer for SocketAddr {
    fn into_server(self) -> SocketAddr {
        self
    }
}

macro_rules! addresses {
    ($($address:ty),*) => {
        $(impl IntoServer for $address {
            fn into_server(self) -> SocketAddr {
                SocketAddr::new(self.into(), PORT)
            }
        })*
    };
}

addresses!(IpAddr, Ipv4Addr, Ipv6Addr);

impl IntoServer for &'static str {
    #[track_caller]
    fn into_server(self) -> SocketAddr {
        match parse(self) {
            Some(server) => server,
            None => panic!("{self:?} is not the address of a server. Write it as \"1.1.1.1\"."),
        }
    }
}

/// Reads `1.1.1.1`, `1.1.1.1:53`, `::1` or `[::1]:53`.
pub(super) fn parse(text: &str) -> Option<SocketAddr> {
    let alone = text.parse::<IpAddr>().ok().map(IntoServer::into_server);
    alone.or_else(|| text.parse().ok())
}
