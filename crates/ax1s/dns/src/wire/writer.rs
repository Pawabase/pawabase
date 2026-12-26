//! Writes messages. Names that were written before are pointed at.

use super::HEADER;
use crate::{Error, Record, Result, name, record::seconds};
use std::collections::HashMap;

/// Pointers have 14 bits.
const POINTER_REACH: usize = 1 << 14;

/// Puts one message together, never larger than its limit.
pub(crate) struct Writer {
    out: Vec<u8>,
    limit: usize,
    /// Where each name, and each end of a name, stands.
    names: HashMap<Vec<u8>, u16>,
}

impl Writer {
    /// Starts after the header, which [`Writer::finish`] fills in.
    pub fn new(limit: usize) -> Self {
        let mut out = Vec::with_capacity(limit.min(1024));
        out.resize(HEADER, 0);
        Self {
            out,
            limit,
            names: HashMap::new(),
        }
    }

    pub fn bytes(&mut self, bytes: &[u8]) {
        self.out.extend_from_slice(bytes);
    }

    pub fn u8(&mut self, number: u8) {
        self.out.push(number);
    }

    pub fn u16(&mut self, number: u16) {
        self.bytes(&number.to_be_bytes());
    }

    pub fn u32(&mut self, number: u32) {
        self.bytes(&number.to_be_bytes());
    }

    /// Bytes after their length in one byte.
    pub fn short(&mut self, bytes: &[u8]) -> Result {
        let length = u8::try_from(bytes.len())
            .map_err(|_| Error::invalid("A part of this record is longer than 255 bytes."))?;
        self.u8(length);
        self.bytes(bytes);
        Ok(())
    }

    /// A name, made shorter when its end was written before.
    pub fn name(&mut self, text: &str) -> Result {
        let wire = name::to_wire(text)?;
        self.wire_name(&wire);
        Ok(())
    }

    /// A name whose bytes are written in full, as some records require.
    pub fn full_name(&mut self, text: &str) -> Result {
        let wire = name::to_wire(text)?;
        self.bytes(&wire);
        Ok(())
    }

    /// The question as it came, with the capitals it came with.
    pub fn question(&mut self, question: &[u8]) {
        let start = self.out.len();
        self.bytes(question);
        let mut at = 0;
        while let Some(length @ 1..) = question.get(at).copied() {
            let end = question.len().saturating_sub(4);
            if let Some(tail) = question.get(at..end) {
                self.remember(tail.to_ascii_lowercase(), start + at);
            }
            at += 1 + usize::from(length);
        }
    }

    fn wire_name(&mut self, mut wire: &[u8]) {
        while let [length @ 1..=255, ..] = wire {
            if let Some(at) = self.names.get(wire) {
                self.u16(0xc000 | *at);
                return;
            }
            self.remember(wire.to_vec(), self.out.len());
            let (label, rest) = wire.split_at(1 + usize::from(*length));
            self.bytes(label);
            wire = rest;
        }
        self.u8(0);
    }

    fn remember(&mut self, name: Vec<u8>, at: usize) {
        if at < POINTER_REACH {
            self.names.entry(name).or_insert(at as u16);
        }
    }

    /// Adds a record, or gives `false` and leaves the message as it was when it does not fit.
    pub fn record(&mut self, record: &Record) -> Result<bool> {
        let start = self.out.len();
        let written = self.write_record(record);
        let fits = self.out.len() <= self.limit;
        if written.is_err() || !fits {
            self.out.truncate(start);
            self.names.retain(|_, at| usize::from(*at) < start);
        }
        written.map(|()| fits)
    }

    fn write_record(&mut self, record: &Record) -> Result {
        self.name(&record.name)?;
        self.u16(record.kind().number());
        self.u16(super::IN);
        self.u32(seconds(record.ttl));
        let length_at = self.out.len();
        self.u16(0);
        self.data(&record.data)?;
        let length = u16::try_from(self.out.len() - length_at - 2)
            .map_err(|_| Error::invalid(format!("A record of {} is too large.", record.name)))?;
        self.out[length_at..length_at + 2].copy_from_slice(&length.to_be_bytes());
        Ok(())
    }

    /// Keeps this many bytes free for what must still come.
    pub fn reserve(&mut self, bytes: usize) {
        self.limit = self.limit.saturating_sub(bytes);
    }

    /// Fills in the header and gives the message.
    pub fn finish(mut self, id: u16, flags: u16, counts: [u16; 4]) -> Vec<u8> {
        let header = [id, flags, counts[0], counts[1], counts[2], counts[3]];
        for (place, number) in self.out.as_chunks_mut().0.iter_mut().zip(header) {
            *place = number.to_be_bytes();
        }
        self.out
    }
}
