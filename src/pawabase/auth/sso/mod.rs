//! An organization's own sign-in: its people use their work account, at Okta, Microsoft Entra,
//! Google Workspace, or anyone who speaks OpenID Connect.
//!
//! A connection belongs to one organization and is only for addresses at the domains it proved are
//! its own: whoever runs that provider can say anything about anyone, and is believed no further.
//! The way there and back is the one of `oauth`; `arrive` is what is different at the end.

mod arrive;
mod connection;

pub use arrive::arrive;
pub use connection::{Connection, Said};
