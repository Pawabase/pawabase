//! The WebSocket: a queue being written out, and frames being read, until either side ends it.
//!
//! Reading and writing are two tasks, so that a client that sends without reading does not stop
//! its own answers, and one that reads slowly can still be heard.

use std::{sync::Arc, time::Duration};

use axum::extract::ws::{CloseFrame, Message, WebSocket};
use futures::{SinkExt, StreamExt, stream::SplitSink};
use serde_json::json;

use crate::{
    connections::{
        close_codes,
        connection::{CloseReason, Connection, OutgoingQueue},
        identity::Identity,
        session::Session,
    },
    state::Realtime,
};

/// How often the other side is asked whether it is still there.
const PING_EVERY: Duration = Duration::from_secs(30);

/// A close frame's reason has 123 bytes.
pub(crate) fn farewell(why: &CloseReason) -> Message {
    let mut end = why.1.len().min(120);
    while !why.1.is_char_boundary(end) {
        end -= 1;
    }
    Message::Close(Some(CloseFrame {
        code: why.0,
        reason: why.1[..end].into(),
    }))
}

/// Takes a connection out of everything when it ends, however it ends.
pub struct Leaving(pub Arc<Realtime>, pub Arc<Connection>);

impl Drop for Leaving {
    fn drop(&mut self) {
        self.0.gone(&self.1);
    }
}

/// One WebSocket from welcome to farewell.
pub(crate) async fn serve_socket(realtime: Arc<Realtime>, who: Identity, mut socket: WebSocket) {
    let (conn, queue) = Connection::new(who, &realtime.limits);
    if let Err(error) = realtime.hub.admit(&conn, &realtime.limits) {
        let _ = socket
            .send(farewell(&CloseReason(close_codes::FULL, error.message)))
            .await;
        return;
    }
    let _leaving = Leaving(realtime.clone(), conn.clone());
    conn.say(json!({"type": "welcome", "connection_id": conn.id, "user_id": conn.who().user_id()}));
    let (sink, mut stream) = socket.split();
    let writer = tokio::spawn(write_frames(sink, queue));
    let mut session = Session::new(realtime.clone(), conn.clone());
    loop {
        // anything from the other side counts, the answers to our pings too
        let message = tokio::select! {
            _ = conn.closed.cancelled() => break,
            message = tokio::time::timeout(realtime.limits.idle, stream.next()) => message,
        };
        match message {
            Ok(Some(Ok(Message::Text(text)))) => {
                if let Err(CloseReason(code, why)) = session.receive(&text).await {
                    conn.close(code, why);
                    break;
                }
            }
            Ok(Some(Ok(Message::Binary(_)))) => {
                conn.say(json!({"type": "error", "error": "invalid_message"}));
            }
            Ok(Some(Ok(Message::Ping(_) | Message::Pong(_)))) => {}
            Ok(Some(Ok(Message::Close(_)) | Err(_)) | None) => break,
            Err(_) => {
                conn.close(1001, "nothing was heard from you");
                break;
            }
        }
    }
    conn.closed.cancel();
    let _ = writer.await;
}

/// Writes the queue out, with a ping now and then, until the connection is closed. Then says
/// why.
async fn write_frames(mut sink: SplitSink<WebSocket, Message>, mut queue: OutgoingQueue) {
    let conn = queue.conn.clone();
    let mut ping = tokio::time::interval(PING_EVERY);
    ping.reset();
    loop {
        let message = tokio::select! {
            frame = queue.next() => match frame {
                Some(frame) => Message::Text(frame),
                None => break,
            },
            _ = ping.tick() => Message::Ping(Default::default()),
        };
        // a reader that takes nothing must not keep this waiting once the connection is closed
        let sent = tokio::select! {
            sent = sink.send(message) => sent,
            _ = conn.closed.cancelled() => break,
        };
        if sent.is_err() {
            conn.closed.cancel();
            return;
        }
    }
    let why = conn.why().unwrap_or(CloseReason(1000, String::new()));
    let _ = tokio::time::timeout(Duration::from_secs(2), async {
        let _ = sink.send(farewell(&why)).await;
        let _ = sink.close().await;
    })
    .await;
}
