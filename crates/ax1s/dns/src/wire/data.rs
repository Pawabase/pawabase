//! What is inside each kind of record.

use super::{Broken, Reader, Writer};
use crate::{Caa, Data, Kind, Mx, Result, Soa, Srv, record::seconds};
use std::time::Duration;

/// The bit of a CAA record that says it must be understood.
const CRITICAL: u8 = 0x80;
/// The largest piece of a text.
const PIECE: usize = 255;

impl Data {
    /// Reads all of `from`, which holds one record's data.
    pub(super) fn read(kind: Kind, mut from: Reader<'_>) -> Result<Self, Broken> {
        let data = match kind {
            Kind::A => Data::A(from.array::<4>()?.into()),
            Kind::Aaaa => Data::Aaaa(from.array::<16>()?.into()),
            Kind::Cname => Data::Cname(from.name()?),
            Kind::Ns => Data::Ns(from.name()?),
            Kind::Ptr => Data::Ptr(from.name()?),
            Kind::Mx => Data::Mx(Mx {
                priority: from.u16()?,
                host: from.name()?,
            }),
            Kind::Txt => Data::Txt(read_text(&mut from)?),
            Kind::Soa => Data::Soa(Soa {
                server: from.name()?,
                mailbox: from.name()?,
                serial: from.u32()?,
                refresh: read_time(&mut from)?,
                retry: read_time(&mut from)?,
                expire: read_time(&mut from)?,
                negative_ttl: read_time(&mut from)?,
            }),
            Kind::Caa => Data::Caa(Caa {
                critical: from.u8()? & CRITICAL != 0,
                tag: String::from_utf8_lossy(from.short()?).to_ascii_lowercase(),
                value: String::from_utf8_lossy(from.rest()).into_owned(),
            }),
            Kind::Srv => Data::Srv(Srv {
                priority: from.u16()?,
                weight: from.u16()?,
                port: from.u16()?,
                target: from.name()?,
            }),
            Kind::Other(kind) => Data::Other {
                kind,
                bytes: from.rest().to_vec(),
            },
        };
        if from.is_done() {
            Ok(data)
        } else {
            Err(Broken)
        }
    }
}

fn read_text(from: &mut Reader<'_>) -> Result<String, Broken> {
    let mut text = from.short()?.to_vec();
    while !from.is_done() {
        text.extend_from_slice(from.short()?);
    }
    Ok(String::from_utf8(text)
        .unwrap_or_else(|error| String::from_utf8_lossy(error.as_bytes()).into_owned()))
}

/// Seconds. A number with the highest bit set counts as none (RFC 2181).
pub(super) fn read_time(from: &mut Reader<'_>) -> Result<Duration, Broken> {
    let seconds = from.u32()?;
    let seconds = if seconds > i32::MAX as u32 {
        0
    } else {
        seconds
    };
    Ok(Duration::from_secs(u64::from(seconds)))
}

impl Writer {
    /// Writes what a record says. Only the old kinds may hold shortened names (RFC 3597).
    pub(super) fn data(&mut self, data: &Data) -> Result {
        match data {
            Data::A(ip) => self.bytes(&ip.octets()),
            Data::Aaaa(ip) => self.bytes(&ip.octets()),
            Data::Cname(name) | Data::Ns(name) | Data::Ptr(name) => self.name(name)?,
            Data::Mx(mx) => {
                self.u16(mx.priority);
                self.name(&mx.host)?;
            }
            Data::Txt(text) if text.is_empty() => self.u8(0),
            Data::Txt(text) => {
                for piece in text.as_bytes().chunks(PIECE) {
                    self.short(piece)?;
                }
            }
            Data::Soa(soa) => {
                self.name(&soa.server)?;
                self.name(&soa.mailbox)?;
                self.u32(soa.serial);
                for time in [soa.refresh, soa.retry, soa.expire, soa.negative_ttl] {
                    self.u32(seconds(time));
                }
            }
            Data::Caa(caa) => {
                self.u8(if caa.critical { CRITICAL } else { 0 });
                self.short(caa.tag.as_bytes())?;
                self.bytes(caa.value.as_bytes());
            }
            Data::Srv(srv) => {
                self.u16(srv.priority);
                self.u16(srv.weight);
                self.u16(srv.port);
                self.full_name(&srv.target)?;
            }
            Data::Other { bytes, .. } => self.bytes(bytes),
        }
        Ok(())
    }
}
