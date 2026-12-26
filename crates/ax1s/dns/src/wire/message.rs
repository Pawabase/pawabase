//! A whole message: the header, the question and the records.

use super::{Broken, HEADER, IN, Reader, UDP_SIZE, Writer, data::read_time};
use crate::{Data, Kind, Record, Result};

/// The bits of the header.
pub(crate) mod flags {
    /// This is an answer.
    pub const ANSWER: u16 = 0x8000;
    /// The server keeps this zone itself.
    pub const AUTHORITY: u16 = 0x0400;
    /// It did not fit; ask again over TCP.
    pub const CUT: u16 = 0x0200;
    /// Please look it up for me.
    pub const RECURSE: u16 = 0x0100;
    /// I do look things up for others.
    pub const RECURSES: u16 = 0x0080;
    /// What is asked for: 0 is a plain question.
    pub const OPCODE: u16 = 0x7800;
}

/// How it went.
pub(crate) mod rcode {
    pub const OK: u16 = 0;
    pub const BAD_FORMAT: u16 = 1;
    pub const FAILED: u16 = 2;
    pub const NO_SUCH_NAME: u16 = 3;
    pub const NOT_IMPLEMENTED: u16 = 4;
    pub const REFUSED: u16 = 5;
    pub const BAD_VERSION: u16 = 16;
}

/// The first twelve bytes.
#[derive(Debug, Clone, Copy)]
pub(crate) struct Header {
    pub id: u16,
    pub flags: u16,
    /// Questions, answers, authority and additional records.
    pub counts: [u16; 4],
}

impl Header {
    pub fn read(from: &mut Reader<'_>) -> Result<Self, Broken> {
        let (id, flags) = (from.u16()?, from.u16()?);
        Ok(Self {
            id,
            flags,
            counts: [from.u16()?, from.u16()?, from.u16()?, from.u16()?],
        })
    }

    pub fn has(&self, flag: u16) -> bool {
        self.flags & flag != 0
    }
}

/// What newer servers and clients say about themselves (RFC 6891).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Edns {
    /// The largest UDP message the sender takes.
    pub size: u16,
    /// The upper bits of the result.
    pub rcode: u8,
    pub version: u8,
    /// Only the bit that asks for signatures is in use.
    pub flags: u16,
}

impl Edns {
    /// What it takes in a message.
    pub const SIZE: usize = 11;
    /// "Send me signatures too."
    pub const SIGNED: u16 = 0x8000;

    pub fn new() -> Self {
        Self {
            size: UDP_SIZE,
            rcode: 0,
            version: 0,
            flags: 0,
        }
    }

    pub fn write(self, to: &mut Writer) {
        to.u8(0);
        to.u16(Kind::OPT.number());
        to.u16(self.size);
        to.bytes(&[self.rcode, self.version]);
        to.u16(self.flags);
        to.u16(0);
    }
}

/// What is asked.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Asked {
    pub name: String,
    pub kind: Kind,
    pub class: u16,
}

impl Asked {
    pub fn read(from: &mut Reader<'_>) -> Result<Self, Broken> {
        Ok(Self {
            name: from.name()?,
            kind: Kind::from(from.u16()?),
            class: from.u16()?,
        })
    }
}

/// A message that was read.
#[derive(Debug, Clone)]
pub(crate) struct Message {
    pub header: Header,
    pub question: Option<Asked>,
    pub answers: Vec<Record>,
    pub authority: Vec<Record>,
    pub edns: Option<Edns>,
}

impl Message {
    /// Reads any bytes. Records of other classes than the internet's are left out.
    pub fn read(bytes: &[u8]) -> Result<Self, Broken> {
        let mut from = Reader::new(bytes);
        let header = Header::read(&mut from)?;
        let question = match header.counts[0] {
            0 => None,
            1 => Some(Asked::read(&mut from)?),
            _ => return Err(Broken),
        };
        let mut edns = None;
        let mut section = |count: u16| -> Result<Vec<Record>, Broken> {
            // The count is only a claim, so nothing is set aside for it.
            let mut records = Vec::new();
            for _ in 0..count {
                match read_record(&mut from)? {
                    Entry::Record(record) => records.push(record),
                    Entry::Edns(found) if edns.is_none() => edns = Some(found),
                    Entry::Edns(_) => return Err(Broken),
                    Entry::OtherClass => {}
                }
            }
            Ok(records)
        };
        let answers = section(header.counts[1])?;
        let authority = section(header.counts[2])?;
        // Of the additional records only EDNS counts: the others are hints nobody asked for.
        section(header.counts[3])?;
        Ok(Self {
            header,
            question,
            answers,
            authority,
            edns,
        })
    }

    /// The result, with the bits EDNS adds.
    pub fn rcode(&self) -> u16 {
        let upper = self.edns.map_or(0, |edns| u16::from(edns.rcode));
        upper << 4 | self.header.flags & 15
    }

    /// The bytes of a question.
    pub fn query(id: u16, name: &str, kind: Kind, edns: bool) -> Result<Vec<u8>> {
        let mut writer = Writer::new(usize::from(UDP_SIZE));
        writer.name(name)?;
        writer.u16(kind.number());
        writer.u16(IN);
        if edns {
            Edns::new().write(&mut writer);
        }
        Ok(writer.finish(id, flags::RECURSE, [1, 0, 0, u16::from(edns)]))
    }
}

enum Entry {
    Record(Record),
    Edns(Edns),
    OtherClass,
}

fn read_record(from: &mut Reader<'_>) -> Result<Entry, Broken> {
    let name = from.name()?;
    let kind = Kind::from(from.u16()?);
    let class = from.u16()?;
    if kind == Kind::OPT {
        let (rcode, version, flags) = (from.u8()?, from.u8()?, from.u16()?);
        let length = from.u16()?;
        from.take(usize::from(length))?;
        return Ok(Entry::Edns(Edns {
            size: class,
            rcode,
            version,
            flags,
        }));
    }
    let ttl = read_time(from)?;
    let length = from.u16()?;
    let data = from.part(usize::from(length))?;
    if class != IN {
        return Ok(Entry::OtherClass);
    }
    Ok(Entry::Record(Record {
        name,
        ttl,
        data: Data::read(kind, data)?,
    }))
}

/// How many bytes the question takes, right after the header.
pub(crate) fn question_length(bytes: &[u8]) -> Result<usize, Broken> {
    let mut from = Reader::new(bytes);
    from.take(HEADER)?;
    Asked::read(&mut from)?;
    Ok(from.at() - HEADER)
}
