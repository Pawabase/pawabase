//! Sends one question to one server, over UDP and, when the answer was cut off, over TCP.
//!
//! Anyone can send a UDP message that pretends to be the answer. So the id and our port are random,
//! and what does not match the server, the id and the question is passed over.

use crate::{
    Kind, Result,
    wire::{Asked, Broken, Header, IN, Message, Reader, flags, rcode},
};
use ax1s_core::{Error, OrError};
use std::{
    io,
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpStream, UdpSocket},
};

/// Larger than what we ask for, for servers that do not listen.
const BUFFER: usize = 4096;

/// Asks, and gives the answer that belongs to the question.
pub(super) async fn exchange(
    server: SocketAddr,
    name: &str,
    kind: Kind,
    edns: bool,
) -> Result<Message> {
    let unreachable = || format!("The DNS server {server} cannot be reached.");
    let id = random_id()?;
    let query = Message::query(id, name, kind, edns)?;
    let expected = Expected { id, name, kind };
    let mut answer = udp(server, &query, &expected)
        .await
        .or_unavailable(unreachable())?;
    let cut = Header::read(&mut Reader::new(&answer)).is_ok_and(|header| header.has(flags::CUT));
    if cut {
        answer = tcp(server, &query).await.or_unavailable(unreachable())?;
    }
    if !expected.fits(&answer) {
        return Err(Error::unavailable(format!(
            "{server} answered another question."
        )));
    }
    Message::read(&answer).or_unavailable(format!("{server} sent an answer that is broken."))
}

fn random_id() -> Result<u16> {
    // `fastrand` would do for speed, but its next numbers can be worked out.
    let number = getrandom::u32().or_error(
        ax1s_core::Kind::Internal,
        "This computer gives no random numbers.",
    )?;
    Ok(number as u16)
}

/// What an answer must have in it.
struct Expected<'a> {
    id: u16,
    name: &'a str,
    kind: Kind,
}

impl Expected<'_> {
    fn fits(&self, bytes: &[u8]) -> bool {
        self.check(bytes).unwrap_or(false)
    }

    fn check(&self, bytes: &[u8]) -> Result<bool, Broken> {
        let mut from = Reader::new(bytes);
        let header = Header::read(&mut from)?;
        if header.id != self.id || !header.has(flags::ANSWER) {
            return Ok(false);
        }
        if header.counts[0] == 0 {
            // Some servers leave out the question when they say no. Never when they say something.
            return Ok(!matches!(
                header.flags & 15,
                rcode::OK | rcode::NO_SUCH_NAME
            ));
        }
        let asked = Asked::read(&mut from)?;
        Ok(asked.name == self.name && asked.kind == self.kind && asked.class == IN)
    }
}

async fn udp(server: SocketAddr, query: &[u8], expected: &Expected<'_>) -> io::Result<Vec<u8>> {
    let socket = random_port(server.is_ipv4()).await?;
    // Connected, so the system only lets messages from this server through.
    socket.connect(server).await?;
    socket.send(query).await?;
    let mut buffer = vec![0; BUFFER];
    loop {
        let length = socket.recv(&mut buffer).await?;
        if expected.fits(&buffer[..length]) {
            buffer.truncate(length);
            return Ok(buffer);
        }
    }
}

/// A socket on a port nobody can guess.
async fn random_port(v4: bool) -> io::Result<UdpSocket> {
    let ip: IpAddr = if v4 {
        Ipv4Addr::UNSPECIFIED.into()
    } else {
        Ipv6Addr::UNSPECIFIED.into()
    };
    for _ in 0..4 {
        let Ok(number) = getrandom::u32() else { break };
        // From 32768 up, where systems pick ports for programs that do not care.
        if let Ok(socket) = UdpSocket::bind((ip, number as u16 | 0x8000)).await {
            return Ok(socket);
        }
    }
    UdpSocket::bind((ip, 0)).await
}

async fn tcp(server: SocketAddr, query: &[u8]) -> io::Result<Vec<u8>> {
    let mut stream = TcpStream::connect(server).await?;
    // A question is far smaller than 64 KB.
    let mut message = (query.len() as u16).to_be_bytes().to_vec();
    message.extend_from_slice(query);
    stream.write_all(&message).await?;
    let length = stream.read_u16().await?;
    let mut answer = vec![0; usize::from(length)];
    stream.read_exact(&mut answer).await?;
    Ok(answer)
}
