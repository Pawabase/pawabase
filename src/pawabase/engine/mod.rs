//! What every part of Pawabase stands on.
//!
//! The parts (`tables`, `auth`, `functions`, `realtime`, `files`, `mail`) use this module and never
//! each other. What two of them need belongs here, or is described here as a trait that one part
//! fulfils and another asks for ([`post`] is an example).
//!
//! | Module                    | What it is for                                                 |
//! |---------------------------|----------------------------------------------------------------|
//! | [`app`]                   | What every request shares, and what runs beside them           |
//! | [`access`], [`caller`]    | Who a request comes from                                       |
//! | [`keys`], [`scopes`]      | The project's API keys and tokens, and what a key is limited to |
//! | [`policy`]                | Who may do what, as data                                       |
//! | [`catalog`]               | The project's tables, their settings and the policies          |
//! | [`db`]                    | The database's connections and changes                         |
//! | [`events`], [`jobs`]      | What happened, and the work nobody waits for                   |
//! | [`post`]                  | Sending email, for parts that do not know how                  |
//! | [`people`]                | What is kept about one person, to hand over or forget          |
//! | [`error`]                 | The one shape of everything that goes wrong                    |
//! | [`allowance`]             | What the project's plan allows, and what was used of it         |
//! | [`net`], [`limits`]       | Asking other people's addresses; counting requests             |
//! | [`crypto`]                | Sealing, hashing and random words                              |
//! | [`settings`], [`trace`]   | What the server was started with; what it does while it answers |

// this folder is a crate of its own; inside it, `crate::engine` still means here
use crate as engine;

pub mod access;
pub mod allowance;
pub mod app;
pub mod caller;
pub mod catalog;
pub mod crypto;
pub mod db;
pub mod error;
pub mod events;
pub mod jobs;
mod json;
pub mod keys;
pub mod limits;
pub mod net;
pub mod people;
pub mod policy;
pub mod post;
pub mod scopes;
pub mod settings;
#[cfg(feature = "testing")]
pub mod testing;
pub mod trace;

pub use access::{Admin, Ctx, Open};
pub use app::App;
pub use caller::{Caller, Credential, Org};
pub use error::{Error, Result};
pub use json::{Json, Maybe};

/// A new id. Ids sort by the time they were made, so "newest first" needs no other column.
pub fn id() -> String {
    ax1s_core::Id::new().to_string()
}
