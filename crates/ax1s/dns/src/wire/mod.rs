//! The bytes of DNS messages (RFC 1035), read and written.

mod data;
mod message;
mod reader;
mod writer;

pub(crate) use message::{Asked, Edns, Header, Message, flags, question_length, rcode};
pub(crate) use reader::Reader;
pub(crate) use writer::Writer;

/// The size of the header of every message.
pub(crate) const HEADER: usize = 12;
/// The largest UDP message we send or ask for: it passes nearly every network in one piece.
pub(crate) const UDP_SIZE: u16 = 1232;
/// What everyone must accept over UDP.
pub(crate) const SMALL_UDP_SIZE: u16 = 512;
/// The class of the internet.
pub(crate) const IN: u16 = 1;

/// The bytes are not a DNS message.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Broken;

impl std::fmt::Display for Broken {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("This is not a DNS message.")
    }
}

impl std::error::Error for Broken {}

#[cfg(test)]
mod tests;
