//! `/realtime/v1/socket`: opening a WebSocket.

use axum::{
    extract::{State, WebSocketUpgrade},
    http::{Extensions, HeaderMap, Uri},
    response::Response,
};
use futures::SinkExt;
use kernel::{Credential, Open, access::Refused};

use crate::{
    connections::{
        close_codes,
        connection::CloseReason,
        identity::Identity,
        socket::{farewell, serve_socket},
    },
    state::RealtimeState,
};

/// `GET /realtime/v1/socket`: upgrades to a WebSocket.
///
/// Also a refusal is told over the socket, with a close code, because a browser does not show a
/// page the status of a failed upgrade.
pub async fn open(
    State(realtime): RealtimeState,
    Open(ctx): Open,
    extensions: Extensions,
    headers: HeaderMap,
    uri: Uri,
    upgrade: WebSocketUpgrade,
) -> Response {
    let refused = match extensions.get::<Refused>() {
        Some(r) => Some(CloseReason(
            match r.code {
                "rate_limit_exceeded" => close_codes::FULL,
                "invalid_token" | "token_expired" | "session_ended" => close_codes::TOKEN,
                _ => close_codes::NO_KEY,
            },
            r.message.clone(),
        )),
        None if ctx.credential == Credential::None => Some(CloseReason(
            close_codes::NO_KEY,
            "an API key is required".into(),
        )),
        None => None,
    };
    let who = Identity::new(&realtime.app, ctx, &headers, &uri);
    // twice the limit is read, so that a frame somewhat too large is answered instead of
    // cutting the line
    let most = realtime.limits.message_bytes * 2;
    upgrade
        .max_message_size(most)
        .max_frame_size(most)
        .on_upgrade(move |mut socket| async move {
            if let Some(why) = refused {
                let _ = socket.send(farewell(&why)).await;
                return;
            }
            serve_socket(realtime, who, socket).await;
        })
}
