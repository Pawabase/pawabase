//! The names you answer for.

mod find;

use crate::{Caa, Data, Error, Kind, Record, Result, Soa, Srv, name};
use ax1s_core::IntoDuration;
use std::{
    collections::HashMap,
    net::{Ipv4Addr, Ipv6Addr},
    time::Duration,
};

/// The most bytes in one text record, so that its message stays under 64 KB.
const LONGEST_TEXT: usize = 60_000;

/// A domain and its records.
///
/// Names are written from the zone's own: `"@"` is the zone itself, `"www"` is `www.example.com`,
/// and `"*"` is every name that has nothing of its own. A full name inside the zone also works.
/// The names a record **points to** are always full: `"mail.example.com"`.
///
/// ```
/// use ax1s_dns::{Kind, Zone};
///
/// let zone = Zone::new("example.com")
///     .ttl("5m")
///     .a("@", [203, 0, 113, 10])
///     .cname("www", "example.com")
///     .mx("@", 10, "mail.example.com")
///     .txt("@", "v=spf1 -all")
///     .a("*", [203, 0, 113, 11])
///     .check()?;
///
/// assert_eq!(zone.answer("anything.example.com", Kind::A).records().len(), 1);
/// # Ok::<(), ax1s_dns::Error>(())
/// ```
///
/// A mistake, such as a name that is not one, is an error when the server starts, or already at
/// [`Zone::check`].
#[derive(Debug, Clone)]
pub struct Zone {
    name: String,
    ttl: Duration,
    soa: Option<Soa>,
    /// Every name in the zone, also those that only have names below them.
    names: HashMap<String, Vec<Record>>,
    mistake: Option<String>,
}

impl Zone {
    /// A zone without records.
    pub fn new(name: impl AsRef<str>) -> Self {
        let mut zone = Self {
            name: String::new(),
            ttl: Duration::from_secs(3600),
            soa: None,
            names: HashMap::new(),
            mistake: None,
        };
        zone.name = zone.clean(name.as_ref());
        zone.names.insert(zone.name.clone(), Vec::new());
        zone
    }

    /// How long others may keep the records that come **after** this line. One hour, unless you
    /// say otherwise.
    pub fn ttl(mut self, ttl: impl IntoDuration) -> Self {
        self.ttl = ttl.into_duration();
        self
    }

    /// An IPv4 address.
    pub fn a(self, name: &str, ip: impl Into<Ipv4Addr>) -> Self {
        self.record(name, Data::A(ip.into()))
    }

    /// An IPv6 address.
    pub fn aaaa(self, name: &str, ip: impl Into<Ipv6Addr>) -> Self {
        self.record(name, Data::Aaaa(ip.into()))
    }

    /// Makes the name another name for `target`. It can then have no other records, and the zone
    /// itself cannot be one.
    pub fn cname(self, name: &str, target: impl Into<String>) -> Self {
        self.record(name, Data::Cname(target.into()))
    }

    /// A mail server. The lowest `priority` is tried first.
    pub fn mx(self, name: &str, priority: u16, host: impl Into<String>) -> Self {
        self.record(name, Data::mx(priority, host))
    }

    /// A text, of any length.
    pub fn txt(self, name: &str, text: impl Into<String>) -> Self {
        self.record(name, Data::Txt(text.into()))
    }

    /// A name server. On a name below the zone, it hands that name and all below it to that server.
    pub fn ns(self, name: &str, server: impl Into<String>) -> Self {
        self.record(name, Data::Ns(server.into()))
    }

    /// Who may give out certificates: `.caa("@", "issue", "letsencrypt.org")`.
    pub fn caa(self, name: &str, tag: impl Into<String>, value: impl Into<String>) -> Self {
        let caa = Caa {
            critical: false,
            tag: tag.into(),
            value: value.into(),
        };
        self.record(name, Data::Caa(caa))
    }

    /// Where a service runs: `.srv("_sip._tcp", 10, 5, 5060, "sip.example.com")`.
    pub fn srv(
        self,
        name: &str,
        priority: u16,
        weight: u16,
        port: u16,
        target: impl Into<String>,
    ) -> Self {
        self.record(
            name,
            Data::Srv(Srv {
                priority,
                weight,
                port,
                target: target.into(),
            }),
        )
    }

    /// The name of an address, in a zone such as `113.0.203.in-addr.arpa`.
    pub fn ptr(self, name: &str, target: impl Into<String>) -> Self {
        self.record(name, Data::Ptr(target.into()))
    }

    /// How the zone is kept. Without this it names the zone's first name server, and
    /// `hostmaster` as the mailbox.
    pub fn soa(mut self, soa: Soa) -> Self {
        let (server, mailbox) = (self.clean(&soa.server), self.clean(&soa.mailbox));
        self.soa = Some(Soa {
            server,
            mailbox,
            ..soa
        });
        self
    }

    /// A record of any kind. The same record twice counts once.
    pub fn record(mut self, name: &str, data: impl Into<Data>) -> Self {
        let data = match data.into() {
            Data::Soa(soa) if name == "@" => return self.soa(soa),
            data => self.clean_data(data),
        };
        let name = self.full_name(name);
        if self.mistake.is_some() {
            return self;
        }
        for above in name::upwards(&name).take_while(|above| *above != self.name) {
            if !self.names.contains_key(above) {
                self.names.insert(above.to_owned(), Vec::new());
            }
        }
        let records = self.names.entry(name.clone()).or_default();
        if records.iter().any(|record| record.data == data) {
            return self;
        }
        let is_alias = data.kind() == Kind::Cname;
        let has_alias = records.iter().any(|record| record.kind() == Kind::Cname);
        let is_alone = !records.is_empty() || name == self.name;
        if has_alias || (is_alias && is_alone) {
            self.wrong(format!("{name} cannot have a CNAME and anything else."));
            return self;
        }
        records.push(Record {
            name,
            ttl: self.ttl,
            data,
        });
        self
    }

    /// Gives the zone back, or an `invalid` error with the first mistake in it.
    pub fn check(self) -> Result<Self> {
        match &self.mistake {
            Some(mistake) => Err(Error::invalid(mistake.clone())),
            None => Ok(self),
        }
    }

    /// The name of the zone.
    pub fn name(&self) -> &str {
        &self.name
    }

    fn wrong(&mut self, mistake: impl Into<String>) {
        self.mistake.get_or_insert(mistake.into());
    }

    fn clean(&mut self, text: &str) -> String {
        name::clean(text).unwrap_or_else(|error| {
            self.wrong(error.message());
            ".".into()
        })
    }

    fn full_name(&mut self, name: &str) -> String {
        if name == "@" {
            return self.name.clone();
        }
        let given = self.clean(name);
        if name::is_within(&given, &self.name) && self.name != "." {
            return given;
        }
        if name.ends_with('.') {
            self.wrong(format!("{name} is not in the zone {}.", self.name));
        }
        if self.name == "." {
            given
        } else {
            self.clean(&format!("{given}.{}", self.name))
        }
    }

    /// Checks what a record says, and cleans the names in it.
    fn clean_data(&mut self, data: Data) -> Data {
        match data {
            Data::Cname(target) => Data::Cname(self.clean(&target)),
            Data::Ns(server) => Data::Ns(self.clean(&server)),
            Data::Ptr(target) => Data::Ptr(self.clean(&target)),
            Data::Mx(mx) => Data::mx(mx.priority, self.clean(&mx.host)),
            Data::Srv(srv) => Data::Srv(Srv {
                target: self.clean(&srv.target),
                ..srv
            }),
            Data::Soa(soa) => {
                self.wrong("The SOA of a zone belongs to its own name, \"@\".");
                Data::Soa(soa)
            }
            Data::Txt(text) => {
                if text.len() > LONGEST_TEXT {
                    self.wrong("A text is longer than 60,000 bytes.");
                }
                Data::Txt(text)
            }
            Data::Caa(caa) => {
                let is_tag = |tag: &str| {
                    (1..=15).contains(&tag.len()) && tag.bytes().all(|b| b.is_ascii_alphanumeric())
                };
                if !is_tag(&caa.tag) || caa.value.len() > LONGEST_TEXT {
                    self.wrong(format!("{:?} is not a CAA tag. Use \"issue\".", caa.tag));
                }
                Data::Caa(Caa {
                    tag: caa.tag.to_ascii_lowercase(),
                    ..caa
                })
            }
            Data::Other { kind, bytes } => {
                let known = !matches!(Kind::from(kind), Kind::Other(_));
                if known || kind == Kind::OPT.number() || bytes.len() > LONGEST_TEXT {
                    self.wrong(format!("Kind {kind} cannot be given as these bytes."));
                }
                Data::Other { kind, bytes }
            }
            address @ (Data::A(_) | Data::Aaaa(_)) => address,
        }
    }
}
