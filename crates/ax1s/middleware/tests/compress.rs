//! Answers get smaller, and stay the same.

use ax1s_http::{App, Body, Middleware, Next, Request, Response, TestApp};
use ax1s_middleware::Compress;
use bytes::Bytes;
use futures_util::{StreamExt, stream};
use std::{
    convert::Infallible,
    io::Read,
    sync::{Arc, Mutex},
    task::{Poll, ready},
    time::Duration,
};

fn text() -> String {
    (0..60_000).map(|i| format!("{i} ")).collect()
}

fn app() -> TestApp {
    App::new()
        .wrap(Compress::new())
        .get("/text", async || {
            (
                [("etag", "\"one\""), ("content-type", "text/plain")],
                text(),
            )
        })
        .get("/small", async || "small")
        .get("/events", async || {
            ([("content-type", "text/event-stream")], text())
        })
        .get("/picture", async || {
            ([("content-type", "image/png")], text())
        })
        .get("/secret", async || {
            ([("cache-control", "private, no-transform")], text())
        })
        .get("/done", async || ([("content-encoding", "zstd")], text()))
        .test()
}

fn unzip(bytes: &[u8]) -> String {
    let mut text = String::new();
    flate2::read::GzDecoder::new(bytes)
        .read_to_string(&mut text)
        .unwrap();
    text
}

fn unbrotli(bytes: &[u8]) -> String {
    let mut text = String::new();
    brotli::Decompressor::new(bytes, 4096)
        .read_to_string(&mut text)
        .unwrap();
    text
}

#[tokio::test]
async fn both_ways_give_the_same_text() {
    let app = app();
    for (accept, name) in [("gzip", "gzip"), ("gzip, br", "br")] {
        let reply = app.get("/text").header("accept-encoding", accept).await;
        assert_eq!(reply.header("content-encoding"), Some(name));
        assert_eq!(reply.header("content-length"), None);
        assert_eq!(reply.header("vary"), Some("accept-encoding"));
        assert_eq!(reply.header("etag"), Some("W/\"one\""));
        assert!(reply.bytes().len() < text().len() / 2);
        let plain = if name == "br" {
            unbrotli(reply.bytes())
        } else {
            unzip(reply.bytes())
        };
        assert!(plain == text());
    }
}

#[tokio::test]
async fn some_things_are_left_alone() {
    let app = app();
    for path in ["/small", "/events", "/picture", "/secret"] {
        let reply = app.get(path).header("accept-encoding", "gzip, br").await;
        assert_eq!(reply.header("content-encoding"), None, "{path}");
        assert_eq!(reply.header("vary"), None, "{path}");
    }
    let reply = app.get("/done").header("accept-encoding", "gzip").await;
    assert_eq!(reply.header("content-encoding"), Some("zstd"));

    // A cache must know that others would get something else.
    let reply = app.get("/text").await;
    assert_eq!(reply.header("content-encoding"), None);
    assert_eq!(reply.header("vary"), Some("accept-encoding"));
    assert_eq!(reply.header("etag"), Some("\"one\""));
    assert!(reply.text() == text());
}

/// Looks at the pieces as they leave.
struct Pieces(Arc<Mutex<Vec<Bytes>>>);
impl Middleware for Pieces {
    async fn call(&self, req: Request, next: Next) -> Response {
        let seen = self.0.clone();
        next.run(req).await.map(|body| {
            let mut body = Box::pin(body);
            Body::stream(stream::poll_fn(move |cx| {
                let frame = ready!(http_body::Body::poll_frame(body.as_mut(), cx));
                let data = frame.map(|frame| frame.map(|f| f.into_data().unwrap()));
                if let Some(Ok(data)) = &data {
                    seen.lock().unwrap().push(data.clone());
                }
                Poll::Ready(data)
            }))
        })
    }
}

#[tokio::test]
async fn a_slow_stream_is_not_held_back() {
    for accept in ["gzip", "br"] {
        let pieces = Arc::default();
        let parts = || {
            stream::iter(0..3).then(async |i| {
                tokio::time::sleep(Duration::from_millis(10)).await;
                Ok::<_, Infallible>(Bytes::from(format!("{{\"n\":{i}}}\n")))
            })
        };
        let app = App::new()
            .wrap(Pieces(Arc::clone(&pieces)))
            .wrap(Compress::new())
            .get("/", move || {
                let body = Body::stream(parts());
                async move { ([("content-type", "application/x-ndjson")], body) }
            })
            .test();
        let reply = app.get("/").header("accept-encoding", accept).await;
        let plain = if accept == "br" {
            unbrotli(reply.bytes())
        } else {
            unzip(reply.bytes())
        };
        assert_eq!(plain, "{\"n\":0}\n{\"n\":1}\n{\"n\":2}\n");
        assert!(pieces.lock().unwrap().len() >= 3, "{accept}");
    }
}
