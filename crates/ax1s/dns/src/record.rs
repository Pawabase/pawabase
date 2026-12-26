//! Records, and what is in them.

use crate::Kind;
use ax1s_core::IntoDuration;
use std::{
    fmt,
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
    time::Duration,
};

/// One record: a name, how long it may be kept, and what it says.
///
/// ```
/// use ax1s_dns::{Data, Kind, Record};
/// let record = Record::new("example.com", "5m", Data::mx(10, "mail.example.com"));
/// assert_eq!(record.kind(), Kind::Mx);
/// assert_eq!(record.to_string(), "example.com 300 MX 10 mail.example.com");
/// ```
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Record {
    /// The name it belongs to.
    pub name: String,
    /// How long others may keep it. Messages carry whole seconds.
    pub ttl: Duration,
    /// What it says.
    pub data: Data,
}

impl Record {
    /// A record for this name.
    pub fn new(name: impl Into<String>, ttl: impl IntoDuration, data: impl Into<Data>) -> Self {
        Self {
            name: name.into(),
            ttl: ttl.into_duration(),
            data: data.into(),
        }
    }

    /// Its kind.
    pub fn kind(&self) -> Kind {
        self.data.kind()
    }
}

/// What a record says.
///
/// Addresses turn into it by themselves: `Record::new("example.com", "5m", ip)`.
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub enum Data {
    /// An IPv4 address.
    A(Ipv4Addr),
    /// An IPv6 address.
    Aaaa(Ipv6Addr),
    /// The name to look at instead.
    Cname(String),
    /// A mail server.
    Mx(Mx),
    /// Text. The pieces of 255 bytes it travels in are put together, and bytes that are not UTF-8
    /// become `�`.
    Txt(String),
    /// A name server of the zone.
    Ns(String),
    /// How the zone is kept.
    Soa(Soa),
    /// Who may give out certificates.
    Caa(Caa),
    /// Where a service runs.
    Srv(Srv),
    /// The name of an address.
    Ptr(String),
    /// A kind this package does not know, as it came.
    Other {
        /// The number of its kind.
        kind: u16,
        /// Its bytes.
        bytes: Vec<u8>,
    },
}

impl Data {
    /// A mail server. The lowest `priority` is tried first.
    pub fn mx(priority: u16, host: impl Into<String>) -> Self {
        Data::Mx(Mx {
            priority,
            host: host.into(),
        })
    }

    /// A text.
    pub fn txt(text: impl Into<String>) -> Self {
        Data::Txt(text.into())
    }

    /// Another name for a name.
    pub fn cname(target: impl Into<String>) -> Self {
        Data::Cname(target.into())
    }

    /// Its kind.
    pub fn kind(&self) -> Kind {
        match self {
            Data::A(_) => Kind::A,
            Data::Aaaa(_) => Kind::Aaaa,
            Data::Cname(_) => Kind::Cname,
            Data::Mx(_) => Kind::Mx,
            Data::Txt(_) => Kind::Txt,
            Data::Ns(_) => Kind::Ns,
            Data::Soa(_) => Kind::Soa,
            Data::Caa(_) => Kind::Caa,
            Data::Srv(_) => Kind::Srv,
            Data::Ptr(_) => Kind::Ptr,
            Data::Other { kind, .. } => Kind::from(*kind),
        }
    }
}

impl From<Ipv4Addr> for Data {
    fn from(ip: Ipv4Addr) -> Self {
        Data::A(ip)
    }
}

impl From<Ipv6Addr> for Data {
    fn from(ip: Ipv6Addr) -> Self {
        Data::Aaaa(ip)
    }
}

impl From<IpAddr> for Data {
    fn from(ip: IpAddr) -> Self {
        match ip {
            IpAddr::V4(ip) => Data::A(ip),
            IpAddr::V6(ip) => Data::Aaaa(ip),
        }
    }
}

/// A mail server.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Mx {
    /// The lowest is tried first.
    pub priority: u16,
    /// Its name. `"."` with priority 0 says: this domain takes no mail.
    pub host: String,
}

/// Where a service runs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Srv {
    /// The lowest is tried first.
    pub priority: u16,
    /// Among equals, how large a part of the visitors it gets.
    pub weight: u16,
    /// The port.
    pub port: u16,
    /// The name of the machine. `"."` says: this service is not offered.
    pub target: String,
}

/// Who may give out certificates for a name.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Caa {
    /// Whoever does not understand the tag must give out nothing.
    pub critical: bool,
    /// `issue`, `issuewild` or `iodef`.
    pub tag: String,
    /// Such as `letsencrypt.org`.
    pub value: String,
}

/// How a zone is kept.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Soa {
    /// The first name server.
    pub server: String,
    /// The mail address of the keeper, written as a name: `admin.example.com`.
    pub mailbox: String,
    /// Goes up with each change.
    pub serial: u32,
    /// How often copies look for changes.
    pub refresh: Duration,
    /// How soon copies try again after a failure.
    pub retry: Duration,
    /// When copies stop answering without news.
    pub expire: Duration,
    /// How long others may keep "there is no such name".
    pub negative_ttl: Duration,
}

impl Soa {
    /// The usual times, serial 1, and "no such name" kept for five minutes.
    ///
    /// ```
    /// let soa = ax1s_dns::Soa::new("ns1.example.com", "dns.admin@example.com");
    /// assert_eq!(soa.mailbox, r"dns\.admin.example.com");
    /// ```
    pub fn new(server: impl Into<String>, email: &str) -> Self {
        let mailbox = match email.rsplit_once('@') {
            Some((person, domain)) => format!("{}.{domain}", person.replace('.', "\\.")),
            None => email.to_owned(),
        };
        Self {
            server: server.into(),
            mailbox,
            serial: 1,
            refresh: Duration::from_secs(7200),
            retry: Duration::from_secs(900),
            expire: Duration::from_secs(1_209_600),
            negative_ttl: Duration::from_secs(300),
        }
    }
}

/// The seconds a message can carry: at most 68 years.
pub(crate) fn seconds(time: Duration) -> u32 {
    u32::try_from(time.as_secs()).map_or(i32::MAX as u32, |secs| secs.min(i32::MAX as u32))
}

impl fmt::Display for Record {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{} {} {} {}",
            self.name,
            seconds(self.ttl),
            self.kind(),
            self.data
        )
    }
}

/// The way zone files write it.
impl fmt::Display for Data {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Data::A(ip) => write!(f, "{ip}"),
            Data::Aaaa(ip) => write!(f, "{ip}"),
            Data::Cname(name) | Data::Ns(name) | Data::Ptr(name) => f.write_str(name),
            Data::Mx(mx) => write!(f, "{} {}", mx.priority, mx.host),
            Data::Txt(text) => write!(f, "{text:?}"),
            Data::Caa(caa) => {
                write!(
                    f,
                    "{} {} {:?}",
                    if caa.critical { 128 } else { 0 },
                    caa.tag,
                    caa.value
                )
            }
            Data::Srv(srv) => {
                write!(
                    f,
                    "{} {} {} {}",
                    srv.priority, srv.weight, srv.port, srv.target
                )
            }
            Data::Soa(soa) => {
                write!(f, "{} {} {}", soa.server, soa.mailbox, soa.serial)?;
                [soa.refresh, soa.retry, soa.expire, soa.negative_ttl]
                    .iter()
                    .try_for_each(|time| write!(f, " {}", seconds(*time)))
            }
            Data::Other { bytes, .. } => {
                write!(f, "\\# {}", bytes.len())?;
                if !bytes.is_empty() {
                    f.write_str(" ")?;
                }
                bytes.iter().try_for_each(|byte| write!(f, "{byte:02x}"))
            }
        }
    }
}
