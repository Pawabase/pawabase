//! The codes a client sees when it is closed.
//!
//! The TypeScript client stops at 4001, refreshes its token at 4003, and connects again after
//! the others.

/// No API key, or one that is not good.
pub const NO_KEY: u16 = 4001;

/// The access token ran out or was taken back.
pub const TOKEN: u16 = 4003;

/// Too many messages, also after being told so.
pub const TOO_FAST: u16 = 4008;

/// Messages were read too slowly.
pub const TOO_SLOW: u16 = 4009;

/// No room for another connection now.
pub const FULL: u16 = 4429;
