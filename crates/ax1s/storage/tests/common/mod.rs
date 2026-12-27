//! A real S3 server of someone else, which checks our signatures, and a line to it that breaks.
#![cfg(feature = "s3")]
#![allow(dead_code)]

use ax1s_storage::{S3, Storage};
use hyper_util::{
    rt::{TokioExecutor, TokioIo},
    server::conn::auto::Builder,
};
use parking_lot::Mutex;
use s3s::{auth::SimpleAuth, service::S3ServiceBuilder};
use s3s_fs::FileSystem;
use std::{net::SocketAddr, path::PathBuf, sync::Arc};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt, copy_bidirectional},
    net::{TcpListener, TcpStream},
};

pub const KEY: &str = "a text of at least 32 letters that nobody knows";

/// A folder that goes when the test ends.
pub struct Folder(pub PathBuf);

impl Folder {
    pub fn new() -> Self {
        let path = std::env::temp_dir().join(format!("ax1s-storage-{}", ax1s_core::Id::new()));
        std::fs::create_dir_all(&path).unwrap();
        Self(path)
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub struct Server {
    pub address: SocketAddr,
    pub folder: Folder,
}

/// With a bucket `files`, for `id` and `secret`.
pub async fn server() -> Server {
    let folder = Folder::new();
    std::fs::create_dir(folder.0.join("files")).unwrap();
    let mut service = S3ServiceBuilder::new(FileSystem::new(&folder.0).unwrap());
    service.set_auth(SimpleAuth::from_single("id", "secret"));
    let service = service.build();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move {
        while let Ok((socket, _)) = listener.accept().await {
            let service = service.clone();
            tokio::spawn(async move {
                let builder = Builder::new(TokioExecutor::new());
                let _ = builder.serve_connection(TokioIo::new(socket), service).await;
            });
        }
    });
    Server { address, folder }
}

pub fn s3(address: SocketAddr) -> S3 {
    S3::at(format!("http://{address}"), "files").key("id", "secret")
}

/// What goes wrong with the next connections.
#[derive(Clone, Copy, Debug)]
pub enum Trouble {
    /// Answers this, and nobody hears of the request.
    Says(&'static str),
    /// Lets the request through, and never gives the answer.
    LosesAnswer,
    /// Lets so many bytes of the answer through.
    CutsAt(usize),
    /// None at all.
    Fine,
    /// Does not answer.
    Silent,
}

/// A line to a server with these troubles, one for each connection. After them, all is well.
/// Every connection takes one request.
pub async fn line(to: SocketAddr, troubles: Vec<Trouble>) -> (SocketAddr, Arc<Mutex<u32>>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let count = Arc::new(Mutex::new(0));
    let seen = count.clone();
    let mut troubles = troubles.into_iter();
    tokio::spawn(async move {
        while let Ok((mut client, _)) = listener.accept().await {
            *seen.lock() += 1;
            let trouble = troubles.next();
            tokio::spawn(async move {
                match trouble {
                    None | Some(Trouble::Fine) => {
                        let mut server = TcpStream::connect(to).await.unwrap();
                        let _ = copy_bidirectional(&mut client, &mut server).await;
                    }
                    Some(Trouble::Says(answer)) => {
                        request(&mut client).await;
                        let _ = client.write_all(answer.as_bytes()).await;
                    }
                    Some(Trouble::Silent) => {
                        request(&mut client).await;
                        tokio::time::sleep(std::time::Duration::from_secs(60)).await;
                    }
                    Some(trouble) => {
                        let asked = request(&mut client).await;
                        let mut server = TcpStream::connect(to).await.unwrap();
                        server.write_all(&asked).await.unwrap();
                        if let Trouble::CutsAt(most) = trouble {
                            let mut some = vec![0; most];
                            let mut at = 0;
                            while at < most {
                                let read = server.read(&mut some[at..]).await.unwrap();
                                client.write_all(&some[at..at + read]).await.unwrap();
                                at += read;
                                if read == 0 {
                                    break;
                                }
                            }
                        } else {
                            let _ = server.read(&mut [0; 4096]).await;
                        }
                    }
                }
            });
        }
    });
    (address, count)
}

/// One whole request.
async fn request(client: &mut TcpStream) -> Vec<u8> {
    let mut all = Vec::new();
    let mut piece = vec![0; 64 << 10];
    loop {
        let read = client.read(&mut piece).await.unwrap_or(0);
        all.extend_from_slice(&piece[..read]);
        let Some(end) = all.windows(4).position(|four| four == b"\r\n\r\n") else {
            if read == 0 {
                return all;
            }
            continue;
        };
        let head = String::from_utf8_lossy(&all[..end]).to_ascii_lowercase();
        let long = head.lines().find_map(|line| line.strip_prefix("content-length: "));
        let long: usize = long.map_or(0, |long| long.trim().parse().unwrap());
        if read == 0 || all.len() >= end + 4 + long {
            return all;
        }
    }
}

/// Every kind of storage, and what has to stay alive for it.
pub async fn all() -> Vec<(&'static str, Storage, Option<Server>, Option<Folder>)> {
    let (server, folder) = (server().await, Folder::new());
    let quick = ax1s_storage::Local::new(folder.0.clone()).quick();
    vec![
        ("memory", Storage::memory(), None, None),
        ("local", Storage::local(quick).unwrap(), None, Some(folder)),
        ("s3", Storage::s3(s3(server.address)).unwrap(), Some(server), None),
    ]
}

/// Bytes that do not repeat.
pub fn noise(count: usize) -> Vec<u8> {
    let mut number = 9u32;
    let next = || {
        number = number.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
        (number >> 24) as u8
    };
    std::iter::repeat_with(next).take(count).collect()
}
