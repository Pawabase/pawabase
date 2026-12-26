//! Messages put together by hand, so that the tests do not trust the code they test.
#![allow(dead_code)]

use ax1s_dns::{Server, Stop};
use std::net::SocketAddr;
use tokio::net::UdpSocket;

/// Runs a server on a free port of this computer.
pub async fn run(server: Server) -> (SocketAddr, Stop) {
    let bound = server.bind("127.0.0.1:0").await.unwrap();
    let found = (bound.addr(), bound.stopper());
    tokio::spawn(bound.run());
    found
}

/// The bytes of a name.
pub fn name(text: &str) -> Vec<u8> {
    let mut bytes = Vec::new();
    for label in text.split('.').filter(|label| !label.is_empty()) {
        bytes.push(label.len() as u8);
        bytes.extend_from_slice(label.as_bytes());
    }
    bytes.push(0);
    bytes
}

/// A question without EDNS.
pub fn question(id: u16, text: &str, kind: u16) -> Vec<u8> {
    let mut bytes = [id.to_be_bytes(), [1, 0], [0, 1], [0, 0], [0, 0], [0, 0]].concat();
    bytes.extend(name(text));
    bytes.extend([kind.to_be_bytes(), [0, 1]].concat());
    bytes
}

/// Adds EDNS to a question without it.
pub fn with_edns(mut question: Vec<u8>, size: u16, version: u8) -> Vec<u8> {
    question[11] = 1;
    question.extend([0, 0, 41]);
    question.extend(size.to_be_bytes());
    question.extend([0, version, 0x80, 0, 0, 0]);
    question
}

/// An answer to `query`: its question, and these addresses.
pub fn answer(query: &[u8], flags: u16, addresses: &[[u8; 4]]) -> Vec<u8> {
    let mut end = 12;
    while query[end] != 0 {
        end += 1 + usize::from(query[end]);
    }
    let mut bytes = query[..end + 5].to_vec();
    bytes[2..4].copy_from_slice(&(0x8000 | flags).to_be_bytes());
    bytes[4..12].copy_from_slice(&[0, 1, 0, addresses.len() as u8, 0, 0, 0, 0]);
    for address in addresses {
        bytes.extend([0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 60, 0, 4]);
        bytes.extend(address);
    }
    bytes
}

/// Sends bytes over UDP and gives what comes back, if anything does.
pub async fn send(server: SocketAddr, bytes: &[u8]) -> Option<Vec<u8>> {
    let socket = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    socket.connect(server).await.unwrap();
    socket.send(bytes).await.unwrap();
    let mut buffer = vec![0; 65_535];
    let wait = std::time::Duration::from_millis(300);
    let length = tokio::time::timeout(wait, socket.recv(&mut buffer))
        .await
        .ok()?
        .unwrap();
    buffer.truncate(length);
    Some(buffer)
}

/// The result in the header of an answer.
pub fn rcode(answer: &[u8]) -> u8 {
    answer[3] & 15
}
