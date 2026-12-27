//! What Core and the functions process say to each other, over sockets in a private folder.

/// Goes with every request between the two, so nothing else on this machine can ask.
pub const WORD: &str = "x-word";

/// How long a call may take, in milliseconds.
pub const TIME: &str = "x-time-ms";

/// Why there is no answer from the function: `time`, `busy`, `crashed` or `too_large`.
pub const ENDED: &str = "x-pawabase-ended";

/// Set by the runner: what the function logged, and whether it threw.
pub const LOGS: &str = "x-pawabase-logs";

pub const FAILED: &str = "x-pawabase-failed";

/// Set by the runner on what a function asks: which call it is.
pub const CALL: &str = "x-call";

/// The largest message between the two.
pub const LARGEST: usize = 40 << 20;

/// About one hop, or worked out again on the way.
pub fn is_hop(name: &str) -> bool {
    matches!(
        name,
        "connection"
            | "keep-alive"
            | "transfer-encoding"
            | "content-length"
            | "upgrade"
            | "te"
            | "trailer"
            | "proxy-authenticate"
            | "proxy-authorization"
            | "proxy-connection"
            | "date"
    )
}
