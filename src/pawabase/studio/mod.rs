//! Studio's own language, answered from the project's own API and database.
//!
//! Studio's pages ask `/studio/api/<service>/…` and `/logs/v1/…`, in words that are older than this server. Nothing here is a second backend: a question is
//! either read from the database with one statement, or passed on to the part of the project that owns the answer, through the same router and the same
//! checks as a request from outside. What a page offers and this server cannot do is said plainly (`not_here_yet`), never pretended.
//!
//! How the folders are laid out:
//!
//! - `routes`: the addresses, and the thin handlers behind them.
//! - `client`: someone in Studio, and how they reach the database and the project's API.
//! - `answer` and `request`: what a call comes to, and the small helpers that read what it was asked with.
//! - `store`: what only Studio writes down, such as descriptions the database has no place for.
//! - one folder or file for each group of pages: `tables`, `database`, `people`, `project`, `functions`, `webhooks`, `files`, `realtime`, `logs`, and so on.

mod answer;
mod client;
mod dashboards;
mod database;
mod files;
mod functions;
mod import;
mod jobs;
mod logs;
mod mail;
mod people;
mod policies;
mod project;
mod realtime;
mod request;
mod routes;
mod store;
mod tables;
mod webhooks;

pub use import::install;
pub use routes::routes;

/// The tables of the `studio` schema. A migration that was released is never edited: a change is a new one.
pub const MIGRATIONS: crate::engine::db::Migrations = &[
    ("studio/0001_studio", include_str!("migrations/0001_studio.sql")),
    ("studio/0002_secrets", include_str!("migrations/0002_secrets.sql")),
    ("studio/0003_imports", include_str!("migrations/0003_imports.sql")),
    ("studio/0004_follow", include_str!("migrations/0004_follow.sql")),
];
