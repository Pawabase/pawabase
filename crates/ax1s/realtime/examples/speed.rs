//! How fast it is: `cargo run --release -p ax1s-realtime --example speed`, with the clients in the
//! same program, so both share the processor. `sockets` and `topics` measure one of the two.

use ax1s_http::{Axis, options};
use ax1s_realtime::{Live, Result, Socket, Update, ws};
use std::{
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering::Relaxed},
    },
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
};

#[ws("/echo")]
async fn echo(mut socket: Socket) -> Result {
    while let Some(frame) = socket.next().await {
        socket.send(frame).await?;
    }
    Ok(())
}

#[ws("/feed")]
async fn feed(mut socket: Socket, live: Live) -> Result {
    socket.subscribe(&live, "feed").await?;
    while socket.next().await.is_some() {}
    Ok(())
}

async fn open(at: std::net::SocketAddr, path: &str) -> TcpStream {
    let mut stream = TcpStream::connect(at).await.unwrap();
    stream.set_nodelay(true).unwrap();
    let ask = format!(
        "GET {path} HTTP/1.1\r\nhost: x\r\nconnection: Upgrade\r\nupgrade: websocket\r\n\
         sec-websocket-version: 13\r\nsec-websocket-key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
    );
    stream.write_all(ask.as_bytes()).await.unwrap();
    let mut head = Vec::new();
    while !head.ends_with(b"\r\n\r\n") {
        head.push(stream.read_u8().await.unwrap());
    }
    stream
}

fn memory() -> f64 {
    let me = std::process::id().to_string();
    let out = std::process::Command::new("ps").args(["-o", "rss=", "-p", &me]).output().unwrap();
    String::from_utf8_lossy(&out.stdout).trim().parse::<f64>().unwrap_or(0.0) / 1024.0
}

async fn topics() {
    for listeners in [1usize, 100, 10_000] {
        let live = Live::memory().history(1 << 14, "1m").history_size("64mb");
        let got = Arc::new(AtomicU64::new(0));
        for _ in 0..listeners {
            let (mut topics, got) = (live.subscribe(["t"]).await.unwrap(), got.clone());
            tokio::spawn(async move {
                loop {
                    match topics.next().await {
                        Update::Message(_) => got.fetch_add(1, Relaxed),
                        Update::Missed(_) => panic!("too slow"),
                    };
                }
            });
        }
        let data = "x".repeat(100);
        let start = Instant::now();
        let mut sent = 0u64;
        while start.elapsed() < Duration::from_secs(2) {
            live.publish("t", &data).await.unwrap();
            sent += 1;
            while sent * listeners as u64 - got.load(Relaxed) > 8000 * listeners as u64 {
                tokio::task::yield_now().await;
            }
        }
        while got.load(Relaxed) < sent * listeners as u64 {
            tokio::task::yield_now().await;
        }
        let time = start.elapsed().as_secs_f64();
        println!(
            "topic, {listeners} listeners: {:.0} published/s, {:.1} million delivered/s",
            sent as f64 / time,
            (sent * listeners as u64) as f64 / time / 1e6
        );
    }
}

async fn sockets() {
    let live = Live::memory().history(1 << 14, "1m").history_size("64mb");
    let app = Axis::new(options! { routes: [echo, feed], share: [live.clone()] });
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let at = listener.local_addr().unwrap();
    tokio::spawn(app.serve(listener));

    let count = Arc::new(AtomicU64::new(0));
    let mut tasks = Vec::new();
    for _ in 0..64 {
        let (mut stream, count) = (open(at, "/echo").await, count.clone());
        tasks.push(tokio::spawn(async move {
            let ask = [&[0x81, 0x80 | 32, 0, 0, 0, 0][..], &[b'x'; 32]].concat();
            let mut answer = [0; 34];
            loop {
                stream.write_all(&ask).await.unwrap();
                stream.read_exact(&mut answer).await.unwrap();
                count.fetch_add(1, Relaxed);
            }
        }));
    }
    tokio::time::sleep(Duration::from_secs(3)).await;
    println!("echo, 64 sockets, one at a time: {} round trips/s", count.load(Relaxed) / 3);
    tasks.iter().for_each(|task| task.abort());

    let before = memory();
    let bytes = Arc::new(AtomicU64::new(0));
    let sockets = 2000u64;
    for _ in 0..sockets {
        let (mut stream, bytes) = (open(at, "/feed").await, bytes.clone());
        tokio::spawn(async move {
            let mut buffer = vec![0; 16 << 10];
            while let Ok(size @ 1..) = stream.read(&mut buffer).await {
                bytes.fetch_add(size as u64, Relaxed);
            }
        });
    }
    while live.listeners("feed") < sockets as usize {
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    let quiet = (memory() - before) * 1024.0 / sockets as f64;
    println!("memory for each quiet socket: {quiet:.0} KB, with 16 KB of the client's in it");

    let one = 100 + 2 + 2; // the text, its quotes and the frame around it
    let mut slowest = Duration::ZERO;
    let start = Instant::now();
    for _ in 0..100 {
        let at = Instant::now();
        let want = bytes.load(Relaxed) + one * sockets;
        live.publish("feed", &"x".repeat(100)).await.unwrap();
        while bytes.load(Relaxed) < want {
            tokio::time::sleep(Duration::from_micros(100)).await;
        }
        slowest = slowest.max(at.elapsed());
    }
    let mean = start.elapsed() / 100;
    println!(
        "one message to {sockets} sockets: {mean:.1?} until the last has it, {slowest:.1?} at worst"
    );

    let (start, first) = (Instant::now(), bytes.load(Relaxed));
    let mut sent = 0;
    while start.elapsed() < Duration::from_secs(4) {
        for _ in 0..20 {
            live.publish("feed", &"x".repeat(100)).await.unwrap();
            sent += 1;
        }
        while sent * sockets * one - (bytes.load(Relaxed) - first) > 2000 * sockets * one {
            tokio::time::sleep(Duration::from_micros(200)).await;
        }
    }
    let rate = (bytes.load(Relaxed) - first) as f64 / one as f64 / start.elapsed().as_secs_f64();
    println!("a stream to {sockets} sockets: {:.1} million messages/s", rate / 1e6);
}

#[tokio::main]
async fn main() {
    let which = std::env::args().nth(1);
    if which.as_deref() != Some("sockets") {
        topics().await;
    }
    if which.as_deref() != Some("topics") {
        sockets().await;
    }
}
