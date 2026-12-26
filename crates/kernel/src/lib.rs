//! What every part of Pawabase stands on: settings, the database, who is calling, policies, the list of tables, events and jobs.
//! The parts (tablo, auth, functions, realtime, files) use this and never each other.

pub mod access;
pub mod app;
pub mod caller;
pub mod catalog;
pub mod crypto;
pub mod db;
pub mod error;
pub mod events;
pub mod jobs;
pub mod keys;
pub mod limits;
pub mod net;
pub mod policy;
pub mod post;
pub mod scopes;
pub mod settings;
pub mod trace;
#[cfg(feature = "testing")]
pub mod testing;

pub use access::{Admin, Ctx, Open};
pub use app::App;
pub use caller::{Caller, Credential, Org};
pub use error::{Error, Result};

/// A new id: sorts by the time it was made.
pub fn id() -> String { ulid::Ulid::new().to_string() }
