//! `/realtime/v1/sse`: listening over an event stream, for whoever cannot or need not open a
//! socket.

use std::{convert::Infallible, time::Duration};

use axum::{
    extract::{Query, State},
    http::{HeaderMap, Uri},
    response::sse::{Event, KeepAlive, Sse},
};
use futures::Stream;
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    channels::rule::Action,
    connections::{connection::Connection, identity::Identity, socket::Leaving},
    state::RealtimeState,
};

/// Channels on one event stream.
const MOST_STREAM_CHANNELS: usize = 20;

/// `?channels=a,b`: which channels to listen to.
#[derive(Deserialize)]
pub struct StreamQuery {
    #[serde(default)]
    channels: String,
}

/// `GET /realtime/v1/sse`: the messages of some channels as an event stream. It cannot be asked
/// anything later, so every channel must be allowed at the start.
pub async fn listen(
    State(realtime): RealtimeState,
    ctx: Ctx,
    Query(query): Query<StreamQuery>,
    headers: HeaderMap,
    uri: Uri,
) -> Result<Sse<impl Stream<Item = Result<Event, Infallible>>>> {
    let channels: Vec<&str> = query
        .channels
        .split(',')
        .map(str::trim)
        .filter(|c| !c.is_empty())
        .collect();
    if channels.is_empty() {
        return Err(Error::invalid("Name at least one channel in ?channels=."));
    }
    if channels.len() > MOST_STREAM_CHANNELS {
        return Err(Error::invalid(format!(
            "One stream has {MOST_STREAM_CHANNELS} channels at most."
        )));
    }
    let who = Identity::new(&realtime.app, ctx, &headers, &uri);
    for channel in &channels {
        realtime.authorize(channel, Action::Subscribe, &who, &Value::Null)?;
    }
    let (conn, queue) = Connection::new(who, &realtime.limits);
    realtime.hub.admit(&conn, &realtime.limits)?;
    let leaving = Leaving(realtime.clone(), conn.clone());
    conn.say(json!({"type": "welcome", "connection_id": conn.id, "channels": channels}));
    for channel in &channels {
        realtime.hub.join(
            &conn,
            channel,
            realtime.sees_presence(channel, &conn.who()),
            &realtime.limits,
        )?;
    }
    let stream = futures::stream::unfold(
        (queue, leaving, false),
        |(mut queue, leaving, over)| async move {
            if over {
                return None;
            }
            if let Some(frame) = queue.next().await {
                return Some((
                    Ok(Event::default().data(frame.as_str())),
                    (queue, leaving, false),
                ));
            }
            // the last thing said is why it ended
            let why = queue.conn.why()?;
            Some((
                Ok(Event::default()
                    .data(json!({"type": "closed", "code": why.0, "reason": why.1}).to_string())),
                (queue, leaving, true),
            ))
        },
    );
    Ok(Sse::new(stream).keep_alive(KeepAlive::new().interval(Duration::from_secs(15))))
}
