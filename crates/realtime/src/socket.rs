//! The WebSocket: a queue being written out, and frames being read, until either side ends it.

use std::{sync::Arc, time::Duration};
use axum::{extract::{State, WebSocketUpgrade, ws::{CloseFrame, Message, WebSocket}}, http::{HeaderMap, Uri, Extensions}, response::Response};
use futures::{SinkExt, StreamExt, stream::SplitSink};
use kernel::{App, Credential, Open, access::Refused};
use serde_json::json;
use crate::{Realtime, conn::{Close, Conn, Queue, code}, session::Session, who::Who};

const PING: Duration = Duration::from_secs(30);

pub async fn open(rt: Arc<Realtime>, State(app): State<Arc<App>>, Open(ctx): Open, extensions: Extensions, headers: HeaderMap, uri: Uri, upgrade: WebSocketUpgrade) -> Response {
    let refused = match extensions.get::<Refused>() {
        Some(r) => Some(Close(match r.code { "rate_limit_exceeded" => code::FULL, "invalid_token" | "token_expired" | "session_ended" => code::TOKEN, _ => code::NO_KEY }, r.message.clone())),
        None if ctx.credential == Credential::None => Some(Close(code::NO_KEY, "an API key is required".into())),
        None => None,
    };
    let who = Who::new(&app, ctx, &headers, &uri);
    // twice the limit is read, so that a frame somewhat too large is answered instead of cutting the line
    let most = rt.limits.message_bytes * 2;
    upgrade.max_message_size(most).max_frame_size(most).on_upgrade(move |mut socket| async move {
        if let Some(why) = refused { let _ = socket.send(farewell(&why)).await; return; }
        run(rt, who, socket).await;
    })
}
/// A close frame's reason has 123 bytes.
fn farewell(why: &Close) -> Message {
    let mut end = why.1.len().min(120);
    while !why.1.is_char_boundary(end) { end -= 1; }
    Message::Close(Some(CloseFrame { code: why.0, reason: why.1[..end].into() }))
}

/// Takes a connection out of everything when it ends, however it ends.
pub struct Leaving(pub Arc<Realtime>, pub Arc<Conn>);
impl Drop for Leaving { fn drop(&mut self) { self.0.gone(&self.1); } }

async fn run(rt: Arc<Realtime>, who: Who, mut socket: WebSocket) {
    let (conn, queue) = Conn::new(who, &rt.limits);
    if let Err(error) = rt.hub.admit(&conn, &rt.limits) { let _ = socket.send(farewell(&Close(code::FULL, error.message))).await; return; }
    let _leaving = Leaving(rt.clone(), conn.clone());
    conn.say(json!({"type": "welcome", "connection_id": conn.id, "user_id": conn.who().user_id()}));
    let (sink, mut stream) = socket.split();
    let writer = tokio::spawn(write(sink, queue));
    let mut session = Session::new(rt.clone(), conn.clone());
    loop {
        // anything from the other side counts, the answers to our pings too
        let message = tokio::select! {
            _ = conn.closed.cancelled() => break,
            message = tokio::time::timeout(rt.limits.idle, stream.next()) => message,
        };
        match message {
            Ok(Some(Ok(Message::Text(text)))) => if let Err(Close(code, why)) = session.receive(&text).await { conn.close(code, why); break },
            Ok(Some(Ok(Message::Binary(_)))) => { conn.say(json!({"type": "error", "error": "invalid_message"})); }
            Ok(Some(Ok(Message::Ping(_) | Message::Pong(_)))) => {}
            Ok(Some(Ok(Message::Close(_)) | Err(_)) | None) => break,
            Err(_) => { conn.close(1001, "nothing was heard from you"); break }
        }
    }
    conn.closed.cancel();
    let _ = writer.await;
}
async fn write(mut sink: SplitSink<WebSocket, Message>, mut queue: Queue) {
    let conn = queue.conn.clone();
    let mut ping = tokio::time::interval(PING);
    ping.reset();
    loop {
        let message = tokio::select! { frame = queue.next() => match frame { Some(frame) => Message::Text(frame), None => break }, _ = ping.tick() => Message::Ping(Default::default()) };
        // a reader that takes nothing must not keep this waiting once the connection is closed
        let sent = tokio::select! { sent = sink.send(message) => sent, _ = conn.closed.cancelled() => break };
        if sent.is_err() { conn.closed.cancel(); return; }
    }
    let why = conn.why().unwrap_or(Close(1000, String::new()));
    let _ = tokio::time::timeout(Duration::from_secs(2), async { let _ = sink.send(farewell(&why)).await; let _ = sink.close().await; }).await;
}
