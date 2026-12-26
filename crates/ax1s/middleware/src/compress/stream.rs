//! Compresses a body while it is being sent.

use super::encoder::Encoder;
use ax1s_core::{Error, Result};
use ax1s_http::Body;
use bytes::Bytes;
use futures_core::Stream;
use http_body::Body as _;
use std::{
    pin::Pin,
    task::{Context, Poll},
};

/// So much is compressed at once, and so much is worth sending on.
const PIECE: usize = 16 * 1024;
const WORTH: usize = 4 * 1024;
/// After so much without a break, other requests get their turn.
const TURN: usize = 256 * 1024;

pub(super) struct Compressed {
    body: Body,
    /// `None` after the end.
    encoder: Option<Encoder>,
    /// Came from the body, and is not compressed yet.
    rest: Bytes,
    /// Whether something is inside the encoder that the caller cannot read yet.
    waiting: bool,
    worked: usize,
}

impl Compressed {
    pub(super) fn new(body: Body, encoder: Encoder) -> Self {
        Self {
            body,
            encoder: Some(encoder),
            rest: Bytes::new(),
            waiting: false,
            worked: 0,
        }
    }

    fn next(&mut self, cx: &mut Context<'_>) -> Poll<Result<Option<Bytes>>> {
        loop {
            let Some(encoder) = &mut self.encoder else {
                return Poll::Ready(Ok(None));
            };
            if !self.rest.is_empty() {
                if self.worked >= TURN {
                    self.worked = 0;
                    cx.waker().wake_by_ref();
                    return Poll::Pending;
                }
                let piece = self.rest.split_to(self.rest.len().min(PIECE));
                encoder.write(&piece)?;
                self.worked += piece.len();
                self.waiting = true;
                if let Some(ready) = encoder.take(WORTH) {
                    return Poll::Ready(Ok(Some(ready.into())));
                }
                continue;
            }
            match Pin::new(&mut self.body).poll_frame(cx) {
                Poll::Ready(Some(frame)) => {
                    if let Ok(data) = frame?.into_data() {
                        self.rest = data;
                    }
                }
                Poll::Ready(None) => {
                    let Some(encoder) = self.encoder.take() else {
                        return Poll::Ready(Ok(None));
                    };
                    return Poll::Ready(Ok(Some(encoder.finish()?.into())));
                }
                // Nothing more for now, so what we have goes out instead of waiting for company.
                Poll::Pending => {
                    self.worked = 0;
                    if std::mem::take(&mut self.waiting) {
                        encoder.flush()?;
                        if let Some(ready) = encoder.take(1) {
                            return Poll::Ready(Ok(Some(ready.into())));
                        }
                    }
                    return Poll::Pending;
                }
            }
        }
    }
}

impl Stream for Compressed {
    type Item = Result<Bytes, Error>;

    fn poll_next(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        let this = self.get_mut();
        let next = this.next(cx);
        if let Poll::Ready(Err(_)) = &next {
            this.encoder = None;
        }
        next.map(Result::transpose)
    }
}
