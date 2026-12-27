//! Counts the bytes of an answer as they are sent. How long an answer is, is often not known before:
//! it may be compressed on its way out, or go on for as long as someone listens.

use std::{
    pin::Pin,
    sync::Arc,
    task::{Context, Poll, ready},
};

use ax1s_http::{Body, Error};
use bytes::Bytes;
use hyper::body::{Body as Sent, Frame, SizeHint};

use crate::engine::{App, allowance::Meter};

pub struct Counted {
    body: Body,
    app: Arc<App>,
}

impl Counted {
    pub fn body(body: Body, app: &Arc<App>) -> Body {
        Body::new(Self { body, app: app.clone() })
    }
}

impl Sent for Counted {
    type Data = Bytes;
    type Error = Error;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Bytes>, Error>>> {
        let frame = ready!(Pin::new(&mut self.body).poll_frame(cx));
        if let Some(Ok(sent)) = &frame
            && let Some(data) = sent.data_ref()
        {
            self.app.allowance.add(Meter::Traffic, data.len() as i64);
        }
        Poll::Ready(frame)
    }

    fn is_end_stream(&self) -> bool {
        self.body.is_end_stream()
    }

    fn size_hint(&self) -> SizeHint {
        self.body.size_hint()
    }
}
