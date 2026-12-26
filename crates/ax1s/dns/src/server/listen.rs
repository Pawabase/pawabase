//! Takes questions from the network and sends the answers back.

use super::respond::{Over, Shared, Step};
use crate::{Error, Result};
use ax1s_core::{Kind as ErrorKind, OrError};
use std::{io, net::SocketAddr, sync::Arc, time::Duration};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream, ToSocketAddrs, UdpSocket, lookup_host},
    sync::{Notify, Semaphore},
    task::JoinSet,
    time::{sleep, timeout},
};

/// No question is larger than this.
const LONGEST_QUESTION: usize = 4096;
/// How many UDP questions may wait for the function at once. More are dropped; they ask again.
const MOST_WAITING: usize = 1024;
/// How long one TCP connection may stay, however busy it is.
const LONGEST_VISIT: Duration = Duration::from_secs(120);
/// How often to look for a port that is free for both UDP and TCP.
const PORT_TRIES: usize = 16;

/// A server that has its address. Nothing is answered until [`Bound::run`].
#[must_use = "a server does nothing until it runs"]
pub struct Bound {
    udp: Arc<UdpSocket>,
    tcp: TcpListener,
    addr: SocketAddr,
    shared: Arc<Shared>,
    stop: Stop,
}

/// Stops a server that runs. Cheap to clone; dropping it does nothing.
#[derive(Debug, Clone, Default)]
pub struct Stop(Arc<Notify>);

impl Stop {
    /// Stops it at once. Questions that are still being answered are dropped; whoever asked tries
    /// again, or asks another server.
    pub fn stop(&self) {
        self.0.notify_one();
    }
}

impl Bound {
    pub(super) async fn new(addr: impl ToSocketAddrs, shared: Shared) -> Result<Self> {
        let mut failure = None;
        for addr in lookup_host(addr)
            .await
            .or_invalid("This is not an address to listen on.")?
        {
            match both(addr).await {
                Ok((udp, tcp)) => {
                    return Ok(Self {
                        addr: tcp.local_addr()?,
                        udp: Arc::new(udp),
                        tcp,
                        shared: Arc::new(shared),
                        stop: Stop::default(),
                    });
                }
                Err(error) => failure = Some((addr, error)),
            }
        }
        let Some((addr, error)) = failure else {
            return Err(Error::invalid("There is no address to listen on."));
        };
        let why = match error.kind() {
            io::ErrorKind::PermissionDenied => "this user may not use that port",
            io::ErrorKind::AddrInUse => "another program has it",
            _ => "the system does not allow it",
        };
        let message = format!("Cannot listen on {addr}: {why}.");
        Err(Error::new(ErrorKind::Unavailable, message).because(error))
    }

    /// Where it listens.
    pub fn addr(&self) -> SocketAddr {
        self.addr
    }

    /// Something to stop it with, from anywhere.
    pub fn stopper(&self) -> Stop {
        self.stop.clone()
    }

    /// Answers until it is stopped.
    pub async fn run(self) -> Result {
        tokio::select! {
            () = serve_udp(&self.udp, &self.shared) => {}
            () = serve_tcp(&self.tcp, &self.shared) => {}
            () = self.stop.0.notified() => {}
        }
        Ok(())
    }
}

/// The same port for UDP and TCP.
async fn both(addr: SocketAddr) -> io::Result<(UdpSocket, TcpListener)> {
    let mut tries = if addr.port() == 0 { PORT_TRIES } else { 1 };
    loop {
        let tcp = TcpListener::bind(addr).await?;
        tries -= 1;
        match UdpSocket::bind(tcp.local_addr()?).await {
            Ok(udp) => return Ok((udp, tcp)),
            // TCP had the port free, but UDP did not: let the system pick another.
            Err(error) if tries > 0 && error.kind() == io::ErrorKind::AddrInUse => {}
            Err(error) => return Err(error),
        }
    }
}

async fn serve_udp(socket: &Arc<UdpSocket>, shared: &Arc<Shared>) {
    let waiting = Arc::new(Semaphore::new(MOST_WAITING));
    let mut tasks = JoinSet::new();
    let mut buffer = vec![0; LONGEST_QUESTION];
    loop {
        let (length, from) = match socket.recv_from(&mut buffer).await {
            Ok(received) => received,
            Err(error) => {
                // On some systems, an earlier answer that could not be delivered is told here.
                tracing::debug!(%error, "a DNS question could not be received");
                sleep(Duration::from_millis(1)).await;
                continue;
            }
        };
        while tasks.try_join_next().is_some() {}
        match shared.start(&buffer[..length], from, Over::Udp) {
            Step::Ignore => {}
            Step::Send(answer) => send(socket, &answer, from).await,
            Step::Ask(pending) => {
                let Ok(place) = waiting.clone().try_acquire_owned() else {
                    tracing::warn!("too many DNS questions at once; one was dropped");
                    continue;
                };
                let (socket, shared) = (socket.clone(), shared.clone());
                tasks.spawn(async move {
                    let _place = place;
                    let answer = shared.finish(pending).await;
                    send(&socket, &answer, from).await;
                });
            }
        }
    }
}

async fn send(socket: &UdpSocket, answer: &[u8], to: SocketAddr) {
    if let Err(error) = socket.send_to(answer, to).await {
        tracing::debug!(%error, %to, "a DNS answer could not be sent");
    }
}

async fn serve_tcp(listener: &TcpListener, shared: &Arc<Shared>) {
    let places = Arc::new(Semaphore::new(shared.limits.connections));
    let mut visits = JoinSet::new();
    loop {
        // When all places are taken, new ones wait with the system until one leaves.
        let Ok(place) = places.clone().acquire_owned().await else {
            return;
        };
        let (stream, from) = match listener.accept().await {
            Ok(accepted) => accepted,
            Err(error) => {
                // Such as too many open files: that passes when others leave.
                tracing::warn!(%error, "a DNS connection could not be taken");
                sleep(Duration::from_millis(50)).await;
                continue;
            }
        };
        while visits.try_join_next().is_some() {}
        let shared = shared.clone();
        visits.spawn(async move {
            let _place = place;
            let visit = timeout(LONGEST_VISIT, visit(stream, from, &shared)).await;
            if let Ok(Err(error)) = visit {
                tracing::debug!(%error, %from, "a DNS connection ended early");
            }
        });
    }
}

/// Answers the questions of one connection, one after the other.
async fn visit(mut stream: TcpStream, from: SocketAddr, shared: &Shared) -> io::Result<()> {
    stream.set_nodelay(true)?;
    let idle = shared.limits.idle;
    while let Some(question) = timeout(idle, read_question(&mut stream)).await?? {
        let answer = match shared.start(&question, from, Over::Tcp) {
            Step::Ignore => return Ok(()),
            Step::Send(answer) => answer,
            Step::Ask(pending) => shared.finish(pending).await,
        };
        // The writer never goes over 65,535 bytes.
        let length = u16::try_from(answer.len()).map_err(io::Error::other)?;
        let mut message = Vec::with_capacity(answer.len() + 2);
        message.extend_from_slice(&length.to_be_bytes());
        message.extend_from_slice(&answer);
        timeout(idle, stream.write_all(&message)).await??;
    }
    Ok(())
}

/// The next question, or nothing when they left or sent something else.
async fn read_question(stream: &mut TcpStream) -> io::Result<Option<Vec<u8>>> {
    let length = match stream.read_u16().await {
        Ok(length) => usize::from(length),
        Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => return Ok(None),
        Err(error) => return Err(error),
    };
    if length > LONGEST_QUESTION {
        return Ok(None);
    }
    let mut question = vec![0; length];
    stream.read_exact(&mut question).await?;
    Ok(Some(question))
}
