//! An app on a real port.

use ax1s_http::*;
use std::time::Duration;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::oneshot,
    time::{sleep, timeout},
};

async fn ask(stream: &mut TcpStream, text: &str) -> String {
    stream.write_all(text.as_bytes()).await.unwrap();
    let mut answer = Vec::new();
    let mut piece = [0; 4096];
    // An answer here ends with its body, which ends with a full stop.
    while !answer.ends_with(b".") && !answer.ends_with(b"}") {
        match timeout(Duration::from_secs(3), stream.read(&mut piece)).await.unwrap().unwrap() {
            0 => break,
            n => answer.extend_from_slice(&piece[..n]),
        }
    }
    String::from_utf8(answer).unwrap()
}

#[tokio::test]
async fn answers_and_stops_politely() {
    let app = Axis::new(options! {
        routes: [
            get("/", async |Peer(peer): Peer| format!("Hello {}.", peer.ip())),
            get("/panic", async || -> () { panic!("on purpose") }),
            post("/count", async |body: String| format!("{} bytes.", body.len())),
            get("/slow", async || {
                sleep(Duration::from_millis(400)).await;
                "Finished."
            }),
        ],
        max_body: "10b",
    });
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel::<()>();
    let server = tokio::spawn(app.serve_until(listener, async { drop(stopped.await) }));

    let mut one = TcpStream::connect(address).await.unwrap();
    let hello = "GET / HTTP/1.1\r\nhost: x\r\n\r\n";
    assert!(ask(&mut one, hello).await.ends_with("Hello 127.0.0.1."));
    assert!(
        ask(&mut one, "GET /panic HTTP/1.1\r\nhost: x\r\n\r\n").await.starts_with("HTTP/1.1 500")
    );
    // The same connection still works.
    assert!(ask(&mut one, hello).await.ends_with("Hello 127.0.0.1."));
    let sent = "POST /count HTTP/1.1\r\nhost: x\r\ntransfer-encoding: chunked\r\n\r\n4\r\nabcd\r\n0\r\n\r\n";
    assert!(ask(&mut one, sent).await.ends_with("4 bytes."));
    let long = "POST /count HTTP/1.1\r\nhost: x\r\ntransfer-encoding: chunked\r\n\r\nb\r\nabcdefghijk\r\n0\r\n\r\n";
    assert!(ask(&mut one, long).await.starts_with("HTTP/1.1 413"));

    let mut two = TcpStream::connect(address).await.unwrap();
    let slow =
        tokio::spawn(async move { ask(&mut two, "GET /slow HTTP/1.1\r\nhost: x\r\n\r\n").await });
    sleep(Duration::from_millis(100)).await;
    stop.send(()).unwrap();
    assert!(slow.await.unwrap().ends_with("Finished."));
    timeout(Duration::from_secs(2), server).await.unwrap().unwrap().unwrap();
    assert!(TcpStream::connect(address).await.is_err());
}

/// Open event streams do not make the app wait for its whole `drain`.
#[tokio::test]
async fn events_end_when_the_app_stops() {
    let app = Axis::new(
        options! { routes: [get("/live", async || Sse::new(futures_util::stream::pending::<Event>()))] },
    );
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel::<()>();
    let server = tokio::spawn(app.serve_until(listener, async { drop(stopped.await) }));
    let mut open = TcpStream::connect(address).await.unwrap();
    open.write_all(b"GET /live HTTP/1.1\r\nhost: x\r\n\r\n").await.unwrap();
    let mut piece = [0; 1024];
    assert!(open.read(&mut piece).await.unwrap() > 0);
    stop.send(()).unwrap();
    timeout(Duration::from_secs(1), server).await.unwrap().unwrap().unwrap();
}
