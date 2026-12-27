//! The WebSocket: a queue being written out, and frames being read, until either side ends it.
//!
//! Both go on at once, so that a client that sends without reading does not stop its own answers,
//! and one that reads slowly can still be heard.

use std::{sync::Arc, time::Duration};

use ax1s_realtime::Socket;
use futures::stream::unfold;
use serde_json::json;

use crate::realtime::{
    connections::{
        close_codes,
        connection::{CloseReason, Connection},
        identity::Identity,
        session::Session,
    },
    state::Realtime,
};

/// How long the other side may take to hear why it is closed.
const GOODBYE: Duration = Duration::from_secs(2);

/// Closes a socket and says why.
pub(crate) async fn farewell(socket: Socket, why: &CloseReason) {
    let _ = tokio::time::timeout(GOODBYE, socket.close(why.0, &why.1)).await;
}

/// Takes a connection out of everything when it ends, however it ends.
pub struct Leaving(pub Arc<Realtime>, pub Arc<Connection>);

impl Drop for Leaving {
    fn drop(&mut self) {
        self.0.gone(&self.1);
    }
}

/// One WebSocket from welcome to farewell.
pub(crate) async fn serve_socket(realtime: Arc<Realtime>, who: Identity, mut socket: Socket) {
    let (conn, queue) = Connection::new(who, &realtime.limits);
    if let Err(error) = realtime.hub.admit(&conn, &realtime.within_plan()) {
        return farewell(socket, &CloseReason(close_codes::FULL, error.message)).await;
    }
    let _leaving = Leaving(realtime.clone(), conn.clone());
    conn.say(json!({"type": "welcome", "connection_id": conn.id, "user_id": conn.who().user_id()}));
    socket.send_all(unfold(queue, async |mut queue| Some((queue.next().await?, queue))));
    let mut session = Session::new(realtime.clone(), conn.clone());
    loop {
        let frame = tokio::select! {
            _ = conn.closed.cancelled() => break,
            frame = socket.next() => frame,
        };
        // It closed, or nothing was heard from it.
        let Some(frame) = frame else { break };
        let Some(text) = frame.text() else {
            conn.say(json!({"type": "error", "error": "invalid_message"}));
            continue;
        };
        if let Err(CloseReason(code, why)) = session.receive(text).await {
            conn.close(code, why);
        }
    }
    conn.closed.cancel();
    farewell(socket, &conn.why().unwrap_or(CloseReason(1000, String::new()))).await;
}
