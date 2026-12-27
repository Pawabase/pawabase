//! WebSockets in the routes of ax1s-http.

mod events;
mod frame;
mod open;
mod serve;
mod socket;

pub use frame::Frame;
pub use open::{Ending, Opening};
pub use serve::{Action, Ask, CLIENT, Verdict, everyone};
pub use socket::Socket;
