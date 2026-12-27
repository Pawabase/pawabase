//! Every address of functions and webhooks, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. Whoever may
//! call a function is decided in [`crate::functions::execution::access`].

pub mod call;
pub mod manage;
pub mod receive;

use ax1s_http::{Routes, routes};
/// What manages functions is sent at most this much: code of 256 KB, written as JSON.
const LARGEST: usize = 8 << 20;

/// Every address under `/functions/v1` and `/webhooks/v1`.
///
/// The first three look at the size of what comes themselves, and answer with words of their own.
pub fn router() -> Routes {
    let open = routes![
        // calling a function, with whatever comes after its name
        call::bare,
        call::deeper,
        // messages from other services
        receive::receive,
    ];
    manage::router().max_body(LARGEST).and(open.max_body(usize::MAX))
}
