//! Pawabase: a backend in one program beside Postgres.
//!
//! The same program does two jobs:
//!
//! - `pawabase` (or `pawabase serve`) is **Core**. It answers every request: data, sign-in,
//!   files, realtime, functions, mail and Studio.
//! - `pawabase functions` holds Spin and runs people's code. Core starts it as a child process, so
//!   a function that takes the runtime down does not take the project down with it.
//!
//! # Where things are
//!
//! | Module        | Address                         | What it does                                  |
//! |---------------|---------------------------------|-----------------------------------------------|
//! | [`engine`]    |                                 | What every part stands on: the database, keys, who is calling, policies, events, jobs |
//! | [`tables`]    | `/rest/v1`                      | The data API                                  |
//! | [`auth`]      | `/auth/v1`                      | People, sessions, ways to sign in, organisations |
//! | [`files`]     | `/storage/v1`                   | Buckets, uploads, links, pictures             |
//! | [`realtime`]  | `/realtime/v1`                  | Channels, presence, live queries              |
//! | [`functions`] | `/functions/v1`, `/webhooks/v1` | Running people's code, schedules, webhooks    |
//! | [`mail`]      | `/mail/v1`                      | Provider, templates, what was sent            |
//! | [`control`]   | `/control/v1`                   | The project itself, its logs and numbers      |
//! | [`studio`]    | `/studio/api`, `/logs/v1`       | Answers the pages of Studio                   |
//! | [`parts`]     |                                 | Puts the parts together                       |
//! | [`server`]    |                                 | Starts, listens, fetches certificates, stops  |
//!
//! A part uses `engine`, and never another part. Only `control`, `parts`, `server` and `studio`
//! know more than one. `tests/boundaries.rs` holds us to it.

pub use pawabase_auth as auth;
pub mod control;
pub use pawabase_engine as engine;
pub use pawabase_files as files;
pub use pawabase_functions as functions;
pub use pawabase_mail as mail;
pub mod parts;
pub use pawabase_realtime as realtime;
pub mod server;
pub mod studio;
pub use pawabase_tables as tables;

#[cfg(test)]
mod tests;
