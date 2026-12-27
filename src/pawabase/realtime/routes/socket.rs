//! `/realtime/v1/socket`: opening a WebSocket.

use std::sync::Arc;

use ax1s_http::{Given, HeaderMap, Response, Uri, get};
use ax1s_realtime::Opening;

use crate::engine::{Credential, Ctx, Open, access::Refused};
use crate::realtime::{
    connections::{
        close_codes,
        connection::CloseReason,
        identity::Identity,
        socket::{farewell, serve_socket},
    },
    state::Realtime,
};

/// Opens a WebSocket.
///
/// Also a refusal is told over the socket, with a close code, because a browser does not show a
/// page the status of a failed upgrade.
#[get("/realtime/v1/socket")]
pub async fn open(
    realtime: Arc<Realtime>,
    ctx: Open,
    refused: Option<Given<Refused>>,
    headers: HeaderMap,
    uri: Uri,
    opening: Opening,
) -> Response {
    answer(realtime, ctx.0, refused, &headers, &uri, opening)
}

/// The same for Studio's page, which asks at an address of its own.
#[get("/studio/ws/realtime")]
pub async fn open_in_studio(
    realtime: Arc<Realtime>,
    ctx: Open,
    refused: Option<Given<Refused>>,
    headers: HeaderMap,
    uri: Uri,
    opening: Opening,
) -> Response {
    answer(realtime, ctx.0, refused, &headers, &uri, opening)
}

fn answer(
    realtime: Arc<Realtime>,
    ctx: Ctx,
    refused: Option<Given<Refused>>,
    headers: &HeaderMap,
    uri: &Uri,
    opening: Opening,
) -> Response {
    let refused = match refused {
        Some(Given(refused)) => Some(CloseReason(
            match refused.code {
                "rate_limit_exceeded" => close_codes::FULL,
                "invalid_token" | "token_expired" | "session_ended" => close_codes::TOKEN,
                _ => close_codes::NO_KEY,
            },
            refused.message,
        )),
        None if ctx.credential == Credential::None => {
            Some(CloseReason(close_codes::NO_KEY, "an API key is required".into()))
        }
        None => None,
    };
    let who = Identity::new(&realtime.app, ctx, headers, uri);
    // Twice the limit is read, so that a frame somewhat too large is answered instead of cutting
    // the line.
    let most = realtime.limits.message_bytes * 2;
    opening.max_message(most).silence(realtime.limits.idle).start(async move |socket| {
        match refused {
            Some(why) => farewell(socket, &why).await,
            None => serve_socket(realtime, who, socket).await,
        }
        Ok(())
    })
}
